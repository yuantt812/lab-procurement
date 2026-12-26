"""Start the workspace on macOS; generic installations can just run uvicorn."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)
WORK = Path(os.getenv("DATA_DIR", ROOT / "var")).resolve()
PORT = 18765
URL = f"http://127.0.0.1:{PORT}"


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), 0.3):
            return True
    except OSError:
        return False


def start(args, log, port):
    binary = shutil.which(args[0])
    if not binary:
        raise SystemExit(args[0] + " 未安装，请按 README 准备相应服务。")
    with log.open("ab") as stream:
        process = subprocess.Popen(
            [binary, *args[1:]],
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=stream,
            start_new_session=True,
            env=service_environment(),
        )
    for _ in range(150):
        if process.poll() is not None:
            raise SystemExit(f"{args[0]} 退出，请查看 {log}")
        if listening(port):
            return
        time.sleep(0.2)
    raise SystemExit(f"{args[0]} 启动超时，请查看 {log}")


def service_environment():
    return {
        k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_PASSWORD", "_TOKEN"))
    }


def start_embedding(services):
    model = ROOT / "var/ragflow/bge-small-zh-v1.5-f16.gguf"
    if not model.is_file():
        raise SystemExit("缺少本机 BGE 向量模型，详见 docs/运行与复现.md。")
    services.mkdir(parents=True, exist_ok=True)
    if not listening(18882):
        start(
            [
                "llama-server",
                "-m",
                str(model),
                "--alias",
                "bge-small-zh-v1.5",
                "--host",
                "127.0.0.1",
                "--port",
                "18882",
                "--embedding",
                "--pooling",
                "cls",
                "-c",
                "512",
                "-b",
                "512",
                "-ub",
                "512",
                "-np",
                "1",
                "-ngl",
                "0",
                "-t",
                "2",
            ],
            services / "embed.log",
            18882,
        )


def start_local_ragflow(services):
    """Resume only the existing private course VM. Never initialize a remote tenant."""
    rf = ROOT / "var/ragflow"
    lima = rf / "lima/bin/limactl"
    if (
        os.getenv("RAGFLOW_BASE_URL", "").rstrip("/") != "http://127.0.0.1:19380"
        or not lima.is_file()
        or not (rf / "lm/rf/lima.yaml").is_file()
    ):
        raise SystemExit("本机 RAGFlow 环境不完整，详见 docs/运行与复现.md。")
    start_embedding(services)
    env = dict(service_environment(), LIMA_HOME=str(rf / "lm"), LIMA_CACHE_HOME=str(rf / "cache"))
    env["PATH"] = str(lima.parent) + os.pathsep + env["PATH"]
    status = subprocess.check_output(
        [lima, "list", "--format", "{{.Status}}", "rf"], env=env, text=True, timeout=20
    ).strip()
    if status != "Running":
        print("正在启动课程专用的 RAGFlow 虚拟机…", flush=True)
        subprocess.run([lima, "start", "-y", "rf"], env=env, check=True, timeout=240)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(90):
        try:
            with opener.open("http://127.0.0.1:19380/api/v1/system/healthz", timeout=3) as response:
                if json.load(response).get("status") == "ok":
                    return
        except (OSError, ValueError):
            pass
        time.sleep(2)
    raise SystemExit("RAGFlow 启动超时，请检查本机 rf 虚拟机中的服务。")


def main():
    if listening(PORT):
        try:
            info = json.load(urllib.request.urlopen(URL + "/api/config", timeout=2))
            assert "DB_PROVIDER" in info
        except Exception:
            raise SystemExit("端口 18765 已被其他应用使用")
        if "--no-open" not in sys.argv:
            webbrowser.open(URL)
        print("机房采购核验已在 " + URL + " 运行。")
        return
    services = WORK / "services"
    services.mkdir(parents=True, exist_ok=True)
    mysql = services / "mysql"
    mp = int(os.getenv("MYSQL_PORT", "3306"))
    if (
        os.getenv("DB_PROVIDER") == "mysql"
        and os.getenv("MYSQL_HOST") == "127.0.0.1"
        and mysql.is_dir()
        and not listening(mp)
    ):
        start(
            [
                "mysqld",
                "--no-defaults",
                "--datadir=" + str(mysql),
                "--bind-address=127.0.0.1",
                "--port=" + str(mp),
                "--mysqlx=0",
                f"--socket=/tmp/lab-proc-{os.getuid()}.sock",
                "--pid-file=" + str(services / "mysql.pid"),
            ],
            services / "mysql.log",
            mp,
        )
    model = WORK / "models/Qwen3-0.6B-Q8_0.gguf"
    local_rag = os.getenv("RULE_PROVIDER") == "ragflow" and os.getenv("RAGFLOW_LOCAL_LIMA") == "1"
    if (
        os.getenv("ROUTER_PROVIDER") == "model"
        and os.getenv("MODEL_BASE_URL") == "http://127.0.0.1:18881/v1"
        and model.exists()
        and not listening(18881)
    ):
        start(
            [
                "llama-server",
                "-m",
                str(model),
                "--alias",
                "local-qwen",
                "--host",
                "127.0.0.1",
                "--port",
                "18881",
                "-c",
                "4096",
                "-np",
                "1",
                "--reasoning",
                "off",
                "-t",
                "2",
            ],
            services / "model.log",
            18881,
        )
    if local_rag:
        start_local_ragflow(services)
    if "--no-open" not in sys.argv:
        from threading import Thread

        def open_ready():
            for _ in range(60):
                if listening(PORT):
                    webbrowser.open(URL)
                    return
                time.sleep(0.25)

        Thread(target=open_ready, daemon=True).start()
    import uvicorn

    uvicorn.run("lab.server:app", host="127.0.0.1", port=PORT)


if __name__ == "__main__":
    main()
