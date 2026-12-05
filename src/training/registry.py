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


def set_current(model_dir: str, version: str) -> None:
    tmp = os.path.join(model_dir, "current.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": version}, f)
    os.replace(tmp, os.path.join(model_dir, "current.json"))  # atomic swap


def load_current(model_dir: str):
    """Return (model, manifest) or None if absent/corrupt."""
    try:
        with open(os.path.join(model_dir, "current.json"), encoding="utf-8") as f:
            version = json.load(f)["version"]
        d = os.path.join(model_dir, version)
        with open(os.path.join(d, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        if file_sha256(os.path.join(d, "model.joblib")) != manifest["model_sha256"]:
            return None
        return joblib.load(os.path.join(d, "model.joblib")), manifest
    except (OSError, KeyError, ValueError):
        return None
