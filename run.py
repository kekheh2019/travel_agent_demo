"""启动入口：python run.py"""

import uvicorn

from backend.config import settings
from backend.main import app

if __name__ == "__main__":
    settings.validate()
    uvicorn.run(app, host=settings.host, port=settings.port, reload=False)
