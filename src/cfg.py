import platform
import os
from dotenv import dotenv_values
from pathlib import Path


class Profile:

    def __init__(self) -> None:
        """"""

        return

    @property
    def project(self) -> Path:
        """
        啟用應用程式時所在的路徑，
        agent 直接在這裡讀寫檔案和執行指令。
        """

        return Path.cwd()

    @property
    def workspace(self) -> Path:
        """
        在啟用應用程式的路徑底下新增一個 .workspace 資料夾，
        存放應用程式自己的資料，例如對話紀錄。
        """

        workspace = self.project / ".workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    @property
    def os(self) -> str:
        """
        獲得作業系統名稱，可以是 "Linux", "Windows", "Darwin"等。 
        """

        return platform.system()

    @property
    def secret(self) -> dict:
        """
        獲得模型訪問的設定，
        從啟用應用程式時所在路徑的 .env 讀取。
        """

        path = Path.cwd() / '.env'
        if not path.exists():
            raise FileNotFoundError(f"找不到設定檔，請在 {path} 建立 .env")

        secret = dict(dotenv_values(path))

        # 舊的 .env 用 API_KEY 這個名稱，沒有 MODEL_KEY 時沿用它。
        secret["MODEL_KEY"] = secret.get("MODEL_KEY") or secret.get("API_KEY")

        names = ["MODEL_NAME", "MODEL_URL", "MODEL_KEY", "MODEL_CONTEXT"]
        missing = [name for name in names if not secret.get(name)]
        if missing:
            raise ValueError(f"{path} 缺少設定：{', '.join(missing)}")

        return secret

    @property
    def model_context(self) -> int:
        """
        模型一次最多能讀多少 token，
        從 .env 的 MODEL_CONTEXT 讀取，決定什麼時候壓縮對話。
        """

        value = self.secret["MODEL_CONTEXT"].strip()
        if not value.isdecimal() or int(value) == 0:
            raise ValueError(f"MODEL_CONTEXT 要是正整數，現在是 {value}")

        return int(value)

    @property
    def approve_write(self) -> bool:
        """寫入、修改、刪除檔案前要不要先問使用者"""

        return self._is_on("APPROVE_WRITE")

    @property
    def approve_execute(self) -> bool:
        """執行指令前要不要先問使用者"""

        return self._is_on("APPROVE_EXECUTE")

    def _is_on(self, name: str) -> bool:
        """讀取 .env 裡的開關，只有明確寫 off 才會關閉"""

        value = self.secret.get(name) or "on"
        return value.strip().lower() not in ["off", "false", "no", "0"]

    @property
    def shell_environment(self) -> dict[str, str]:
        """
        獲得執行指令時需要的環境變數，
        只挑必要的，避免把其他金鑰交給 agent 執行的指令。
        """

        names = [
            "PATH", "HOME", "LANG", "TERM",
            # Windows 執行指令時需要的。
            "SYSTEMROOT", "COMSPEC", "PATHEXT", "TEMP", "TMP",
            "USERPROFILE", "APPDATA", "LOCALAPPDATA",
        ]
        return {name: os.environ[name] for name in names if name in os.environ}

    pass
