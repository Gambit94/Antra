"""Gambit94 desktop entry point. Delegate existing commands to Antra."""
import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace


def tidal_library(args):
    from antra.core.external_music_fetcher import ExternalMusicFetcher

    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--tidal-library", action="store_true")
    options = parser.parse_args(args)
    try:
        settings = json.loads(options.config.read_text(encoding="utf-8"))
        cfg = SimpleNamespace(**{k: v for k, v in settings.items() if k.startswith("tidal_")})
        data = ExternalMusicFetcher(cfg).tidal_library()
        return {"type": "tidal_library", "data": data}
    except Exception:
        return {"type": "error", "message": "Could not load TIDAL. Check your connection or sign in again."}


if __name__ == "__main__":
    if "--review-versions" in sys.argv[1:]:
        try:
            from antra.core.versions import review
            cfg = Path(sys.argv[sys.argv.index("--config") + 1])
            directory = json.loads(cfg.read_text(encoding="utf-8"))["download_path"]
            if not directory or not Path(directory).expanduser().is_absolute():
                raise ValueError("Choose an absolute music folder in Settings.")
            result = review(directory, json.load(sys.stdin), cfg.resolve().parent)
        except Exception as exc:
            result = {"error": str(exc)}
        print(json.dumps(result), flush=True)
    elif "--tidal-library" in sys.argv[1:]:
        print(json.dumps(tidal_library(sys.argv[1:])), flush=True)
    else:
        import os
        from antra import json_cli
        if os.environ.get("ANTRA_QUEUE_METRICS") == "1":
            from antra.core.desktop_queue import DesktopQueue
            json_cli.AntraService = DesktopQueue
        json_cli.main()
