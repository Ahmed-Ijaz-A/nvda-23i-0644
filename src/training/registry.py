"""Purpose: versioned model files, manifest.json, model_sha256, atomic current pointer, load."""
import hashlib
import json
import os
import shutil

import joblib


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def save_model(model_dir: str, model, manifest: dict) -> dict:
    """Write models/<version>/{model.joblib,manifest.json}; version = nvda-<model sha[:12]>."""
    os.makedirs(model_dir, exist_ok=True)
    tmp = os.path.join(model_dir, ".tmp-candidate")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    joblib.dump(model, os.path.join(tmp, "model.joblib"))
    sha = file_sha256(os.path.join(tmp, "model.joblib"))
    manifest = {**manifest, "model_sha256": sha, "model_version": f"nvda-{sha[:12]}"}
    with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    final = os.path.join(model_dir, manifest["model_version"])
    shutil.rmtree(final, ignore_errors=True)
    os.rename(tmp, final)
    return manifest


def _read_pointer(model_dir: str) -> dict:
    try:
        with open(os.path.join(model_dir, "current.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def set_current(model_dir: str, version: str) -> None:
    """Atomically point `current` at version; the old current becomes `previous` (rollback target)."""
    old = _read_pointer(model_dir).get("version")
    tmp = os.path.join(model_dir, "current.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": version, "previous": old if old != version else _read_pointer(model_dir).get("previous")}, f)
    os.replace(tmp, os.path.join(model_dir, "current.json"))  # atomic swap


def update_manifest(model_dir: str, version: str, extra: dict) -> dict:
    path = os.path.join(model_dir, version, "manifest.json")
    with open(path, encoding="utf-8") as f:
        m = {**json.load(f), **extra}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2, sort_keys=True)
    return m


def append_record(model_dir: str, rec: dict) -> None:
    """Append-only promotion/rejection audit trail."""
    with open(os.path.join(model_dir, "promotions.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, sort_keys=True, allow_nan=False) + "\n")


def load_version(model_dir: str, version: str):
    """Return (model, manifest) if the files exist and the model hash matches the manifest, else None."""
    try:
        d = os.path.join(model_dir, version)
        with open(os.path.join(d, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        if file_sha256(os.path.join(d, "model.joblib")) != manifest["model_sha256"]:
            return None
        return joblib.load(os.path.join(d, "model.joblib")), manifest
    except (OSError, KeyError, ValueError):
        return None


def load_current(model_dir: str):
    """Load the current model; if it is missing or corrupt fall back to the previous one."""
    ptr = _read_pointer(model_dir)
    for key in ("version", "previous"):
        if ptr.get(key):
            loaded = load_version(model_dir, ptr[key])
            if loaded:
                return loaded
    return None
