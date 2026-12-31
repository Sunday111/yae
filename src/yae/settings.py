from pathlib import Path
import os


def data_dir() -> Path:
    return Path(os.environ.get("YAE_DATA_DIR") or "~/yae_data").expanduser().resolve()
