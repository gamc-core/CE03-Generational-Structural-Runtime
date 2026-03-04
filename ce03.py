#!/usr/bin/env python3
import os
import sys
import json
import uuid
import hashlib
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

RUNTIME_DIR = os.path.join(BASE_DIR, "runtime")
GEN_DIR = os.path.join(RUNTIME_DIR, "generations")
LOG_DIR = os.path.join(RUNTIME_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "events.log")

ACTIVE_GEN_FILE = os.path.join(RUNTIME_DIR, "active_generation.json")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")

# ----------------------------
# TIME / LOG
# ----------------------------

def utc_now_z():
    return datetime.utcnow().isoformat() + "Z"

def log_event(event_type, *details):
    os.makedirs(LOG_DIR, exist_ok=True)
    detail_str = " | ".join(str(d) for d in details)
    line = f"{utc_now_z()} | {event_type}"
    if detail_str:
        line += f" | {detail_str}"
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")

# ----------------------------
# UTIL
# ----------------------------

def fail(message):
    print("ERROR:", message)
    log_event("ERROR", message)
    sys.exit(1)

def load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        fail(f"Invalid JSON or missing file: {path}")

def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def sha256_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def read_input(args):
    # --file path
    if len(args) >= 3 and args[2] == "--file":
        if len(args) < 4:
            fail("Missing file path after --file")
        file_path = args[3]
        if not os.path.exists(file_path):
            fail("File not found")
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read()

    # direct string
    if len(args) >= 3 and args[2] != "--file":
        return " ".join(args[2:])

    # stdin
    if not sys.stdin.isatty():
        return sys.stdin.read()

    fail("No valid input provided")

# ----------------------------
# GENERATIONS
# ----------------------------

def ensure_runtime():
    os.makedirs(GEN_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)

    if not os.path.exists(CONFIG_FILE):
        fail("Missing config.json")

    if not os.path.exists(ACTIVE_GEN_FILE):
        # bootstrap gen_0001
        gen_id = "gen_0001"
        init_generation(gen_id)
        save_json(ACTIVE_GEN_FILE, {"active_generation": gen_id})
        log_event("BOOTSTRAP", gen_id)

def init_generation(gen_id: str):
    gen_path = os.path.join(GEN_DIR, gen_id)
    storage = os.path.join(gen_path, "storage")
    os.makedirs(storage, exist_ok=True)

    meta_path = os.path.join(gen_path, "gen_meta.json")
    if not os.path.exists(meta_path):
        save_json(meta_path, {
            "generation": gen_id,
            "created_at": utc_now_z(),
            "closed": False
        })

def get_active_gen():
    ensure_runtime()
    data = load_json(ACTIVE_GEN_FILE)
    gen_id = data.get("active_generation")
    if not gen_id:
        fail("active_generation.json missing 'active_generation'")
    init_generation(gen_id)
    return gen_id

def gen_paths(gen_id):
    gen_path = os.path.join(GEN_DIR, gen_id)
    storage = os.path.join(gen_path, "storage")
    cycle_file = os.path.join(gen_path, "cycle_closed.json")
    meta_file = os.path.join(gen_path, "gen_meta.json")
    return gen_path, storage, cycle_file, meta_file

def list_json_files(storage_path):
    if not os.path.exists(storage_path):
        return []
    return [f for f in os.listdir(storage_path) if f.endswith(".json")]

# ----------------------------
# CE01-LITE (CELL CREATION + VERIFY)
# ----------------------------

def create_cell(text: str):
    gen_id = get_active_gen()
    _, storage, cycle_file, _ = gen_paths(gen_id)

    # If cycle already closed, prevent creation in this generation
    if os.path.exists(cycle_file):
        fail(f"Generation is closed: {gen_id}")

    text = text if text is not None else ""
    if not text.strip():
        fail("Empty input not allowed")

    cell_id = str(uuid.uuid4())
    cell = {
        "id": cell_id,
        "timestamp": utc_now_z(),
        "raw_text": text,
        "length": len(text),
        "word_count": len(text.split()),
        "line_count": len(text.splitlines()),
        "hash": sha256_hash(text),
        "closed": True
    }

    file_path = os.path.join(storage, f"{cell_id}.json")
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(cell, f, indent=2)

    log_event("CELL_CREATE", gen_id, cell_id, cell["hash"])
    print(json.dumps(cell, indent=2))

def verify_generation(gen_id: str):
    _, storage, _, _ = gen_paths(gen_id)
    files = list_json_files(storage)
    corrupted = 0

    for filename in files:
        path = os.path.join(storage, filename)
        try:
            cell = load_json(path)
            recalculated = sha256_hash(cell.get("raw_text", ""))
            if recalculated != cell.get("hash"):
                print(f"{gen_id}/{filename}: CORRUPTED")
                corrupted += 1
            else:
                print(f"{gen_id}/{filename}: VALID")
        except Exception:
            print(f"{gen_id}/{filename}: CORRUPTED")
            corrupted += 1

    print("\nTotal corrupted:", corrupted)
    return corrupted == 0

# ----------------------------
# CE02-LITE (CYCLE EVAL + CLOSE)
# ----------------------------

def load_config():
    cfg = load_json(CONFIG_FILE)
    if "threshold" not in cfg or not isinstance(cfg["threshold"], int):
        fail("config.json missing valid integer 'threshold'")
    if "max_generations" not in cfg or not isinstance(cfg["max_generations"], int):
        fail("config.json missing valid integer 'max_generations'")
    return cfg

def evaluate_cycle():
    cfg = load_config()
    threshold = cfg["threshold"]

    gen_id = get_active_gen()
    _, storage, cycle_file, meta_file = gen_paths(gen_id)

    # already closed
    if os.path.exists(cycle_file):
        print("Status: CYCLE_CLOSED")
        log_event("CYCLE_STATUS", gen_id, "CYCLE_CLOSED")
        return

    total = len(list_json_files(storage))

    if total >= threshold:

        print("Status: SATURATED")
        log_event("CYCLE_STATUS", gen_id, "SATURATED", total, threshold)

        data = {
            "closed": True,
            "closed_at": utc_now_z(),
            "final_total": total,
            "threshold": threshold
        }
        save_json(cycle_file, data)

        meta = load_json(meta_file)
        meta["closed"] = True
        meta["closed_at"] = data["closed_at"]
        save_json(meta_file, meta)

        print("CYCLE CLOSED")
        log_event("CYCLE_CLOSE", gen_id, total, threshold)
    else:
        print("Total cells:", total)
        print("Threshold:", threshold)
        print("Status: STABLE")
        log_event("CYCLE_STATUS", gen_id, "STABLE", total, threshold)

# ----------------------------
# TRANSITION (GENERATION ADVANCE)
# ----------------------------

def next_gen_id(current: str) -> str:
    # current: gen_0001
    n = int(current.split("_")[1])
    return f"gen_{n+1:04d}"

def advance_generation():
    cfg = load_config()
    gen_id = get_active_gen()
    _, _, cycle_file, _ = gen_paths(gen_id)

    # must be closed to advance
    if not os.path.exists(cycle_file):
        fail(f"Cannot advance: active generation not closed ({gen_id})")

    # compute next
    nxt = next_gen_id(gen_id)
    n = int(nxt.split("_")[1])
    if n > cfg["max_generations"]:
        fail("max_generations limit reached")

    init_generation(nxt)
    save_json(ACTIVE_GEN_FILE, {"active_generation": nxt})
    log_event("GEN_ADVANCE", gen_id, "->", nxt)
    print("ADVANCED:", gen_id, "->", nxt)

# ----------------------------
# STATUS / FREEZE CHECK
# ----------------------------

def status():
    gen_id = get_active_gen()
    _, storage, cycle_file, meta_file = gen_paths(gen_id)
    total = len(list_json_files(storage))
    closed = os.path.exists(cycle_file)
    meta = load_json(meta_file)

    print("Active generation:", gen_id)
    print("Cells:", total)
    print("Closed:", closed)
    print("Meta:", json.dumps(meta, indent=2))

def freeze_check():
    """
    Freeze-ready for AF3 when:
    - runtime folders exist
    - config valid
    - active_generation exists
    - all generations up to active are hash-valid
    - no active generation corruption
    - behavior deterministic & explicit failure paths present
    """
    ensure_runtime()
    _ = load_config()

    data = load_json(ACTIVE_GEN_FILE)
    active = data.get("active_generation")
    if not active:
        print("NOT_READY: active_generation missing")
        return

    # verify all generations directories found
    gens = sorted([d for d in os.listdir(GEN_DIR) if d.startswith("gen_")])
    if not gens:
        print("NOT_READY: no generations found")
        return

    # verify all generations are valid (hash)
    for g in gens:
        ok = verify_generation(g)
        if not ok:
            print(f"NOT_READY: corrupted cells in {g}")
            return

    print("READY_TO_FREEZE")

# ----------------------------
# CLI
# ----------------------------

def main():
    ensure_runtime()

    if len(sys.argv) < 2:
        print("Commands: create | eval | advance | status | verify | freeze_check")
        return

    cmd = sys.argv[1]

    if cmd == "create":
        text = read_input(sys.argv)
        create_cell(text)

    elif cmd == "eval":
        evaluate_cycle()

    elif cmd == "advance":
        advance_generation()

    elif cmd == "status":
        status()

    elif cmd == "verify":
        # verify all gens
        gens = sorted([d for d in os.listdir(GEN_DIR) if d.startswith("gen_")])
        for g in gens:
            verify_generation(g)

    elif cmd == "freeze_check":
        freeze_check()

    else:
        print("Unknown command.")

if __name__ == "__main__":
    main()