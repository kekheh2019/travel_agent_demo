"""读取运行配置。API Key 只留在后端，不会发给前端。"""

from pathlib import Path
import sys

from dotenv import load_dotenv
import os


def _app_root() -> Path:
    """开发时用项目根目录；打成交付程序后用打包目录。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


ROOT_DIR = _app_root()
DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT_DIR / "data")))
load_dotenv(ROOT_DIR / ".env")
if not (ROOT_DIR / ".env").exists():
    load_dotenv(Path.cwd() / ".env")


class Settings:
    """集中管理环境变量，启动时就能发现缺项。"""

    llm_base_url: str = os.getenv("LLM_BASE_URL", "").strip()
    llm_api_key: str = os.getenv("LLM_API_KEY", "").strip()
    llm_model: str = os.getenv("LLM_MODEL", "qwen-plus").strip()
    host: str = os.getenv("APP_HOST", "127.0.0.1")
    port: int = int(os.getenv("APP_PORT", "8000"))
    advisor_name: str = "小满"

    def validate(self) -> None:
        missing = []
        if not self.llm_base_url:
            missing.append("LLM_BASE_URL")
        if not self.llm_api_key:
            missing.append("LLM_API_KEY")
        if not self.llm_model:
            missing.append("LLM_MODEL")
        if missing:
            raise RuntimeError("缺少配置：" + "、".join(missing) + "。请检查项目根目录的 .env 文件。")


settings = Settings()
