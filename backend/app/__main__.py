import sys

import uvicorn

from app.config import get_settings
from app.main import app


def main() -> None:
    settings = get_settings()
    try:
        settings.validate_credentials()
    except ValueError as exc:
        sys.exit(str(exc))
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
