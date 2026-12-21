import json
import time
import urllib.request

# --- config ---
RA_USER = "your_ra_username"
RA_API_KEY = "your_ra_api_key"
PHONEBOX_URL = "http://127.0.0.1:8765/api/push/"
ES_API_URL = "http://127.0.0.1:1234/runningGame"
ES_SYSTEMS_URL = "http://127.0.0.1:1234/systems"
PUSH_VAR_1 = "ra_infos"
PUSH_VAR_2 = "ra_infos2"

LOCAL_POLL_INTERVAL = 15   # Seconds - ES API and Phonbox update interval
RA_POLL_INTERVAL = 120     # Seconds - RA API update interval (when game with cheevos is running)

# --- variables ---

# cache for Batocera systems (Mega Drive, MSX, SNES,...)
systems_cache = {}

# playtime tracker
session_tracker = {
    "game_id": None,
    "start_time": 0,
    "base_gametime": 0,
}

# Retroachievements cache
ra_cache = {
    "initial_loaded": False,
    "last_fetch": 0,
    "last_cheevos_id": None,
    "user_name": RA_USER,
    "softcore_points": "0",
    "completed_games": 0,
    "mastered_games": 0,
    "awarded": 0,
    "total_cheevos": 0,
    "progress": 0,
    "score_achieved": 0,
    "total_game_points": 0,
}

# --- functions ---
def fetch_json(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "PhoneBox-RA-Bridge/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def format_playtime(seconds):
    # convert seconds to days, hours, and minutes (e.g., 1d 5h 3m)
    if not seconds or seconds <= 0:
        return "0m"
    
    total_seconds = int(seconds)
    days = total_seconds // 86400
    hours = (total_seconds % 86400) // 3600
    minutes = (total_seconds % 3600) // 60

    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0 or days > 0:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")

    return " ".join(parts)


def get_live_playtimes(game_id, base_gametime):
    # session and total playtime in seconds
    now = time.time()
    base_sec = int(base_gametime) if base_gametime else 0

    if game_id != session_tracker["game_id"]:
        session_tracker["game_id"] = game_id
        session_tracker["start_time"] = now
        session_tracker["base_gametime"] = base_sec

    elapsed = int(now - session_tracker["start_time"])
    total_playtime = format_playtime(session_tracker["base_gametime"] + elapsed)
    session_playtime = format_playtime(elapsed)
    return total_playtime, session_playtime


def get_system_fullname(system_name):
    # retrieve ES system names
    if not system_name:
        return "Unknown"

    if not systems_cache:
        try:
            es_systems = fetch_json(ES_SYSTEMS_URL, timeout=5)
            systems_list = es_systems.values() if isinstance(es_systems, dict) else es_systems
            for sys_item in systems_list:
                if isinstance(sys_item, dict) and sys_item.get("name"):
                    systems_cache[sys_item["name"]] = sys_item.get("fullname", sys_item["name"])
        except Exception as e:
            print(f"[{time.strftime('%H:%M:%S')}] Error retrieving es_systems: {e}")

    return systems_cache.get(system_name, system_name)


def refresh_ra_data(cheevos_id):
    # retrieve RA data from API
    print(f"[{time.strftime('%H:%M:%S')}] Connecting to RetroAchievements API...")

    summary_url = (
        f"https://retroachievements.org/API/API_GetUserSummary.php"
        f"?u={RA_USER}&y={RA_API_KEY}&g=1&a=1"
    )
    summary = fetch_json(summary_url)

    user_awards_url = (
        f"https://retroachievements.org/API/API_GetUserAwards.php"
        f"?u={RA_USER}&y={RA_API_KEY}"
    )
    user_awards = fetch_json(user_awards_url)

    ra_cache["user_name"] = summary.get("User", RA_USER)
    ra_cache["softcore_points"] = f"{int(summary.get('TotalSoftcorePoints', 0)):,}".replace(",", ".")
    ra_cache["completed_games"] = int(user_awards.get("BeatenSoftcoreAwardsCount", 0))
    ra_cache["mastered_games"] = int(user_awards.get("CompletionAwardsCount", 0))

    has_cheevos = bool(cheevos_id and str(cheevos_id).strip() not in ("", "0", "None"))
    if has_cheevos:
        game_url = (
		    f"https://retroachievements.org/API/API_GetGameInfoAndUserProgress.php"
		    f"?g={cheevos_id}&u={RA_USER}&y={RA_API_KEY}"
        )
        game = fetch_json(game_url)

        awarded = int(game.get("NumAwardedToUser", 0))
        total_cheevos = int(game.get("NumAchievements", 0))
        progress = round((awarded / total_cheevos) * 100, 1) if total_cheevos > 0 else 0

        achievements = game.get("Achievements", {})
        score_achieved = 0
        total_game_points = 0
        if isinstance(achievements, dict):
            score_achieved = sum(
                int(ach.get("Points", 0))
                for ach in achievements.values()
                if ach.get("DateEarned") or ach.get("DateEarnedHardcore")
            )
            total_game_points = sum(int(ach.get("Points", 0)) for ach in achievements.values())

        ra_cache["awarded"] = awarded
        ra_cache["total_cheevos"] = total_cheevos
        ra_cache["progress"] = progress
        ra_cache["score_achieved"] = score_achieved
        ra_cache["total_game_points"] = total_game_points
    else:
        ra_cache["awarded"] = 0
        ra_cache["total_cheevos"] = 0
        ra_cache["progress"] = 0
        ra_cache["score_achieved"] = 0
        ra_cache["total_game_points"] = 0

    ra_cache["last_cheevos_id"] = cheevos_id if has_cheevos else None
    ra_cache["last_fetch"] = time.time()
    ra_cache["initial_loaded"] = True


def update_phonebox():
    # retrieve running game from ES API
    es_api = None
    try:
        es_api = fetch_json(ES_API_URL, timeout=3)
    except Exception:
        pass

    is_game_running = bool(es_api and isinstance(es_api, dict) and es_api.get("name"))
    cheevos_id = (es_api.get("cheevosId") or es_api.get("cheevosID")) if is_game_running else None
    has_cheevos = bool(cheevos_id and str(cheevos_id).strip() not in ("", "0", "None"))
    normalized_cheevos_id = str(cheevos_id).strip() if has_cheevos else None

    # update RA stats
    now = time.time()
    need_initial = not ra_cache["initial_loaded"]
    active_ra_update = has_cheevos and (
        (now - ra_cache["last_fetch"]) >= RA_POLL_INTERVAL
        or normalized_cheevos_id != ra_cache["last_cheevos_id"]
    )
    just_finished_ra_game = (not has_cheevos) and (ra_cache["last_cheevos_id"] is not None)

    if need_initial or active_ra_update or just_finished_ra_game:
        try:
            refresh_ra_data(normalized_cheevos_id)
        except Exception as e:
            print(f"[{time.strftime('%H:%M:%S')}] Fehler bei RA-Abfrage (nutze Cache): {e}")

    items = [
        {"label": "User", "value": ra_cache["user_name"]},
        {"label": "Score", "value": ra_cache["softcore_points"]},
        {"label": "Beaten games", "value": f"{ra_cache['completed_games']} ({ra_cache['mastered_games']}🏆)"},
    ]

    progress = 0

    if is_game_running:
        # game is running
        es_id = es_api.get("id") or es_api.get("path") or es_api.get("name")
        es_name = es_api.get("name", "Unknown")
        es_system_name = es_api.get("systemName", "")
        es_genre = es_api.get("genre", "")
        es_base_gametime = es_api.get("gametime", 0)
        es_gametime, es_session_gametime = get_live_playtimes(es_id, es_base_gametime)
        console_fullname = get_system_fullname(es_system_name)
        items.append({"label": "Game", "value": es_name})
        items.append({"label": "System", "value": console_fullname})
        if es_genre and str(es_genre).strip().lower() not in ("", "unknown", "none"):
            items.append({"label": "Genre", "value": str(es_genre).strip()})

        if has_cheevos:
            #game has achievements
            progress = ra_cache["progress"]
            items.append({
                "label": "Game score",
                "value": f"{ra_cache['score_achieved']:,} / {ra_cache['total_game_points']:,}".replace(",", "."),
            })
            items.append({
                "label": "Achievements",
                "value": f"{ra_cache['awarded']} / {ra_cache['total_cheevos']}",
            })
        items.append({"label": "Session playtime", "value": es_session_gametime})
        items.append({"label": "Total playtime", "value": es_gametime})

        widget2_title = es_name
        widget2_sub = f"{ra_cache['awarded']} / {ra_cache['total_cheevos']}" if has_cheevos else console_fullname
        log_status = f"{es_name} ({ra_cache['awarded']}/{ra_cache['total_cheevos']})" if has_cheevos else f"{es_name} (Ohne RA)"

    else:
        # no game is running
        session_tracker["game_id"] = None
        items.append({"label": "Game", "value": "EmulationStation"})
        items.append({"label": "System", "value": "Batocera"})

        widget2_title = "EmulationStation"
        widget2_sub = "Batocera"
        log_status = "EmulationStation (Batocera Menü)"

    # PhoneBox payload
    payload = {
        "title": "RetroAchievements",
        "icon": "🏆",
        "progress": progress,
        "items": items,
    }

    payload2 = {
        "title": widget2_title,
        "icon": "🏆",
        "progress": progress,
        "value": progress,
        "sub": widget2_sub,
    }

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        PHONEBOX_URL + PUSH_VAR_1,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        print(f"[{time.strftime('%H:%M:%S')}] Update Widget 1: {log_status} -> HTTP {resp.status}")

    data = json.dumps(payload2).encode("utf-8")
    req = urllib.request.Request(
        PHONEBOX_URL + PUSH_VAR_2,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        print(f"[{time.strftime('%H:%M:%S')}] Update Widget 2: {widget2_title} - {progress}% -> HTTP {resp.status}")


# main
if __name__ == "__main__":
    print("\nBatocera PhoneBox Sync\n----------------------\n")
    print(f"Starting Batocera PhoneBox Sync -> ES Sync {LOCAL_POLL_INTERVAL}s | RA sync {RA_POLL_INTERVAL}s (when Game with cheevos is running)\n")
    while True:
        try:
            update_phonebox()
        except Exception as e:
            print(f"[{time.strftime('%H:%M:%S')}] PhoneBox API Error: {e}")
        time.sleep(LOCAL_POLL_INTERVAL)
