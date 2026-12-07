"""Create .env from .env.example with a random SECRET_KEY."""

import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / ".env.example"
ENV = ROOT / ".env"
PLACEHOLDER = "SECRET_KEY=replace-with-a-random-32-byte-string"


def main() -> None:
    if ENV.exists():
        print(".env already exists; leaving it unchanged.")
        return

    text = EXAMPLE.read_text(encoding="utf-8")
    if PLACEHOLDER not in text:
        raise SystemExit("SECRET_KEY placeholder not found in .env.example")

    text = text.replace(
        PLACEHOLDER, f"SECRET_KEY={secrets.token_urlsafe(32)}"
    )
    ENV.write_text(text, encoding="utf-8")
    print("created .env with a random SECRET_KEY")
    print("fill DEEPSEEK_API_KEY / GLM_API_KEY before starting")


if __name__ == "__main__":
    main()
