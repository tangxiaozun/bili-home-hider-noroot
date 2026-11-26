#!/usr/bin/env python3
"""Build and install one locally signed, embedded-module Bilibili APK."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "tv.danmaku.bili"
MODULE_PACKAGE = "io.github.tangxiaozun.bilihomehider"
LSPATCH_NAME = "lspatch-v1.2-487-release.jar"
LSPATCH_URL = "https://github.com/JingMatrix/LSPatch/releases/download/v1.2/" + LSPATCH_NAME
LSPATCH_SHA256 = "d238fdc414d121b7fa454d8b4ccf420df3a8c97d563761861ff92bd9c5da2165"
KEY_ALIAS = "bili-home-hider"


class WorkflowError(Exception):
    """An actionable failure that must stop the workflow before the next step."""


def run(command, *, env=None, cwd=None, binary=False):
    """Capture child output without logging signing passwords in its arguments."""
    result = subprocess.run(
        [str(part) for part in command], cwd=cwd, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=not binary,
    )
    if result.returncode:
        output = result.stderr or result.stdout
        if binary:
            output = output.decode("utf-8", errors="replace")
        raise WorkflowError(f"{Path(command[0]).name} 执行失败：\n{output.strip()}")
    return result.stdout if binary else result.stdout + result.stderr


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, value):
    """Replace state atomically; the containing directory is private."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(path)


def is_patched(path):
    try:
        with zipfile.ZipFile(path) as apk:
            return any(name in apk.namelist() for name in (
                "assets/lspatch/config.json", "assets/lspatch/original.apk",
                "assets/lspatch/origin.apk",
            ))
    except zipfile.BadZipFile as error:
        raise WorkflowError(f"不是有效的 APK/ZIP：{path}") from error


def fetch_lspatch(directory):
    """Only the pinned release bytes may be passed to Java."""
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / LSPATCH_NAME
    if destination.exists():
        if sha256(destination) != LSPATCH_SHA256:
            raise WorkflowError(f"LSPatch SHA-256 不匹配；请删除后重试：{destination}")
        return destination
    temporary = directory / (LSPATCH_NAME + ".download")
    try:
        request = urllib.request.Request(LSPATCH_URL, headers={"User-Agent": "bili-home-hider"})
        with urllib.request.urlopen(request, timeout=60) as source, temporary.open("wb") as target:
            shutil.copyfileobj(source, target)
        if sha256(temporary) != LSPATCH_SHA256:
            raise WorkflowError("下载的 LSPatch SHA-256 不匹配，已拒绝执行。")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


class Workflow:
    def __init__(self, args, root=ROOT):
        self.args = args
        self.root = Path(root).resolve()
        self.local = self.root / ".local"
        self.local.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.local.chmod(0o700)
        config = self.local / "config.json"
        self.settings = json.loads(config.read_text()) if config.exists() else {}
        port = self.args.adb_port if self.args.adb_port is not None else os.getenv("ANDROID_ADB_SERVER_PORT") or self.settings.get("adb_port", 5037)
        self.args.adb_port = int(port)
        if not 1 <= self.args.adb_port <= 65535:
            raise WorkflowError("--adb-port 必须在 1–65535 之间")
        self.env = os.environ.copy()
        self.serial = None

    def toolchain(self):
        sdk_hint = self.args.sdk or os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or self.settings.get("sdk")
        candidates = [Path(sdk_hint).expanduser()] if sdk_hint else [
            Path.home() / "Library/Android/sdk", Path.home() / "Android/Sdk",
        ]
        self.sdk = next((path.resolve() for path in candidates if path.is_dir()), None)
        if self.sdk is None:
            raise WorkflowError("找不到 Android SDK；请安装 Android Studio SDK，并设置 ANDROID_HOME 或 --sdk。")
        java_hint = self.args.java_home or os.getenv("JAVA_HOME") or self.settings.get("java_home")
        if not java_hint and sys.platform == "darwin":
            try:
                java_hint = run(["/usr/libexec/java_home", "-v", "21"]).strip()
            except WorkflowError:
                pass  # An unregistered JDK can still be supplied through PATH.
        self.java = str(Path(java_hint).expanduser() / "bin/java") if java_hint else shutil.which("java")
        if not self.java or not Path(self.java).is_file():
            raise WorkflowError("找不到 Java 21；请设置 JAVA_HOME 或 --java-home。")
        version = run([self.java, "-version"])
        if not re.search(r'version "21(?:[.\"])', version):
            raise WorkflowError("此工作流需要 Java 21；请用 --java-home 指定 JDK 21。")
        self.keytool = str(Path(self.java).resolve().with_name("keytool"))
        if not Path(self.keytool).is_file():
            raise WorkflowError("JDK 缺少 keytool；请安装完整 JDK 21。")
        java_home = str(Path(self.java).resolve().parent.parent)
        self.env.update(JAVA_HOME=java_home, ANDROID_HOME=str(self.sdk), ANDROID_SDK_ROOT=str(self.sdk))
        self.env["PATH"] = str(Path(self.java).parent) + os.pathsep + self.env.get("PATH", "")
        versions = sorted(
            (self.sdk / "build-tools").glob("*"),
            key=lambda path: tuple(int(part) for part in re.findall(r"\d+", path.name)), reverse=True,
        )
        build_tools = next((path for path in versions if (path / "aapt").is_file() and (path / "apksigner").is_file()), None)
        if build_tools is None:
            raise WorkflowError("SDK 缺少 Android SDK Build-Tools（aapt/apksigner）；请在 SDK Manager 中安装。")
        self.aapt = build_tools / "aapt"
        self.apksigner = build_tools / "apksigner"
        self.adb = self.args.adb or self.settings.get("adb") or str(self.sdk / "platform-tools/adb")
        if not (shutil.which(self.adb) or Path(self.adb).is_file()):
            raise WorkflowError("找不到 adb；请安装 SDK Platform-Tools 或传入 --adb。")

    def adb_run(self, *arguments, selected=True):
        command = [self.adb, "-P", str(self.args.adb_port)]
        if selected:
            if self.serial is None:
                raise WorkflowError("尚未选择设备。")
            command += ["-s", self.serial]
        return run(command + list(arguments), env=self.env)

    def connect(self):
        output = self.adb_run("devices", "-l", selected=False)
        devices = {}
        for line in output.splitlines():
            if not line.strip() or line.startswith(("List of devices", "*")):
                continue
            fields = line.split()
            if len(fields) >= 2:
                devices[fields[0]] = fields[1]
        if self.args.serial:
            serial = self.args.serial
            if serial not in devices:
                raise WorkflowError(f"未找到指定设备 {serial}；请检查 USB 调试和 adb 端口。")
        else:
            if len(devices) != 1:
                raise WorkflowError("需要恰好一台设备；连接多台时必须用 --serial 明确选择。")
            serial = next(iter(devices))
        if devices[serial] != "device":
            raise WorkflowError(f"设备 {serial} 状态为 {devices[serial]}；请解锁并允许 USB 调试。")
        self.serial = serial
        page_size = self.adb_run("shell", "getconf", "PAGESIZE").strip()
        if page_size != "4096":
            raise WorkflowError(
                f"设备内存页大小为 {page_size}；目前只支持 4096 字节。"
                "16 KiB 设备存在 LSPatch 上游问题，已停止安装："
                "https://github.com/JingMatrix/LSPatch/issues/140"
            )
        return serial

    def installed_paths(self):
        packages = self.adb_run("shell", "pm", "list", "packages", PACKAGE).splitlines()
        if f"package:{PACKAGE}" not in packages:
            return []
        output = self.adb_run("shell", "pm", "path", PACKAGE)
        paths = [line[len("package:"):] for line in output.splitlines() if line.startswith("package:")]
        if len(paths) != 1:
            raise WorkflowError("设备上是 split APK 或无法读取 base.apk；目前仅支持单 APK，请提供完整的原版 APK。")
        return paths

    def inspect(self, path, *, original=False, package=PACKAGE):
        if not Path(path).is_file():
            raise WorkflowError(f"找不到 APK：{path}")
        patched = is_patched(path)
        if original and patched:
            raise WorkflowError("输入 APK 已被 LSPatch 修改，不能再次嵌套修补；请使用 .local/originals 中的原版备份。")
        badging = run([self.aapt, "dump", "badging", path], env=self.env)
        match = re.search(r"^package: name='([^']+)'", badging, re.MULTILINE)
        if match is None or match.group(1) != package:
            raise WorkflowError(f"APK 包名必须为 {package}，已拒绝继续。")
        if re.search(r"^package:.*\bsplit=|^uses-split:", badging, re.MULTILINE):
            raise WorkflowError("不支持 split APK；需要完整的单 APK 安装包。")
        certificates = run([self.apksigner, "verify", "--verbose", "--print-certs", path], env=self.env)
        signers = sorted(set(re.findall(
            r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})\s*$",
            certificates, re.MULTILINE,
        )))
        if not signers:
            raise WorkflowError("apksigner 未返回有效的签名证书 SHA-256，已拒绝继续。")
        return {"sha256": sha256(path), "signers": [signer.lower() for signer in signers], "patched": patched}

    def backup(self, source):
        info = self.inspect(source, original=True)
        directory = self.local / "originals"
        directory.mkdir(exist_ok=True)
        target = directory / (info["sha256"] + ".apk")
        if not target.exists():
            shutil.copy2(source, target)
            target.chmod(0o600)
        if sha256(target) != info["sha256"]:
            raise WorkflowError(f"原版备份已损坏：{target}")
        return target

    def signing(self, *, create):
        directory = self.local / "signing"
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
        keystore, credentials = directory / "bili.p12", directory / "credentials.json"
        if keystore.exists() != credentials.exists():
            raise WorkflowError("签名私钥或密码文件缺失；请恢复完整 .local/signing 备份，不能重新生成替代密钥。")
        if not keystore.exists():
            if not create:
                raise WorkflowError("缺少 .local/signing 私钥；请恢复备份或先运行 prepare。")
            password = secrets.token_urlsafe(32)
            key_env = dict(self.env, BILI_KEY_PASSWORD=password)
            run([
                self.keytool, "-genkeypair", "-keystore", keystore, "-storetype", "PKCS12",
                "-storepass:env", "BILI_KEY_PASSWORD", "-keypass:env", "BILI_KEY_PASSWORD",
                "-alias", KEY_ALIAS, "-keyalg", "RSA", "-keysize", "3072", "-validity", "10000",
                "-dname", "CN=Bili Home Hider Local", "-noprompt",
            ], env=key_env)
            keystore.chmod(0o600)
            write_json(credentials, {"password": password})
        keystore.chmod(0o600)
        credentials.chmod(0o600)
        password = json.loads(credentials.read_text())["password"]
        certificate = run([
            self.keytool, "-exportcert", "-alias", KEY_ALIAS, "-keystore", keystore,
            "-storepass:env", "BILI_KEY_PASSWORD",
        ], env=dict(self.env, BILI_KEY_PASSWORD=password), binary=True)
        return keystore, password, hashlib.sha256(certificate).hexdigest()

    def doctor(self):
        self.toolchain()
        serial = self.connect()
        paths = self.installed_paths()
        write_json(self.local / "config.json", {
            "sdk": str(self.sdk), "java_home": self.env["JAVA_HOME"],
            "adb": self.adb, "adb_port": self.args.adb_port,
        })
        print(f"Java 21 / SDK / adb 就绪。设备：{serial}；内存页：4096 字节。")
        print("哔哩哔哩：单 APK。" if paths else "哔哩哔哩：未安装；prepare 需要 --original-apk。")
        print(f"本地私钥、原版备份和构建产物：{self.local}")

    def prepare(self):
        self.toolchain()
        build = Path(tempfile.mkdtemp(prefix="build-", dir=self.local))
        if self.args.original_apk:
            source = Path(self.args.original_apk).expanduser().resolve()
        else:
            self.connect()
            paths = self.installed_paths()
            if not paths:
                raise WorkflowError("设备未安装哔哩哔哩；请用 --original-apk 提供完整原版 APK。")
            source = build / "pulled.apk"
            self.adb_run("pull", paths[0], source)
            if is_patched(source):
                installed_info = self.inspect(source)
                previous = self.prepared()
                _, _, signer = self.signing(create=False)
                if installed_info["signers"] != [signer]:
                    raise WorkflowError("设备上修补版的签名不属于此工作流；请提供完整原版 APK。")
                source.unlink()
                source = self.resolve_record(previous["original"])
                print(f"设备上已是本地修补版，本次使用已保存的原版：{source}", flush=True)
        original = self.backup(source)
        if source == build / "pulled.apk":
            source.unlink()
        print(f"原版已备份：{original}", flush=True)
        jar = fetch_lspatch(self.local / "tools")
        keystore, password, signer = self.signing(create=True)
        print("正在编译首页屏蔽模块…", flush=True)
        run([self.root / "gradlew", "--no-daemon", ":app:assembleDebug"], cwd=self.root, env=self.env)
        module = build / "module.apk"
        shutil.copy2(self.root / "app/build/outputs/apk/debug/app-debug.apk", module)
        self.inspect(module, package=MODULE_PACKAGE)
        output = build / "output"
        output.mkdir()
        print("正在使用固定版本 LSPatch 嵌入模块…", flush=True)
        # LSPatch v1.2 --keystore takes path, store password, alias, key password.
        run([
            self.java, "-jar", jar, original, "--output", output,
            "--sigbypasslv", "2", "--embed", module,
            "--keystore", keystore, password, KEY_ALIAS, password,
        ], env=self.env)
        patched = list(output.glob("*.apk"))
        if len(patched) != 1:
            raise WorkflowError("LSPatch 没有生成唯一 APK；原版备份已保留。")
        info = self.inspect(patched[0])
        if not info["patched"] or info["signers"] != [signer]:
            raise WorkflowError("输出 APK 缺少 LSPatch 标记或不是由本地私钥签名，已拒绝安装。")
        state = {
            "version": 1,
            "original": self.record(original), "patched": self.record(patched[0]),
            "signer": signer,
        }
        if (self.local / "prepared.json").exists():
            previous = self.prepared()
            if "recovery_original" in previous:
                recovery = self.resolve_record(previous["recovery_original"])
                self.inspect(recovery, original=True)
                state["recovery_original"] = previous["recovery_original"]
        write_json(self.local / "prepared.json", state)
        print(f"准备完成：{patched[0]}\n原版、私钥和产物已保留；现在可运行 install。")

    def record(self, path):
        return {"path": str(path.relative_to(self.local)), "sha256": sha256(path)}

    def resolve_record(self, record):
        path = (self.local / record["path"]).resolve()
        if not path.is_relative_to(self.local.resolve()) or not path.is_file():
            raise WorkflowError("产物记录指向无效路径；请重新 prepare。")
        if sha256(path) != record["sha256"]:
            raise WorkflowError(f"保存后的 APK 已改变，拒绝安装：{path}")
        return path

    def prepared(self):
        path = self.local / "prepared.json"
        if not path.exists():
            raise WorkflowError("尚无准备完成的 APK；请先运行 prepare。")
        state = json.loads(path.read_text())
        if state["version"] != 1:
            raise WorkflowError("不支持的产物记录版本；请重新 prepare。")
        return state

    def install(self, *, restore=False):
        self.toolchain()
        state = self.prepared()
        original = self.resolve_record(state.get("recovery_original", state["original"]))
        self.inspect(original, original=True)
        target = original if restore else self.resolve_record(state["patched"])
        target_info = self.inspect(target, original=restore)
        local_signer = state["signer"] if restore else self.signing(create=False)[2]
        if not restore and (
            not target_info["patched"] or target_info["signers"] != [local_signer] or state["signer"] != local_signer
        ):
            raise WorkflowError("待安装 APK 与本地私钥不匹配；请重新 prepare。")
        self.connect()
        paths = self.installed_paths()
        replace = False
        if paths:
            with tempfile.TemporaryDirectory(prefix="installed-", dir=self.local) as directory:
                installed = Path(directory) / "base.apk"
                self.adb_run("pull", paths[0], installed)
                installed_info = self.inspect(installed)
                replace = installed_info["signers"] != target_info["signers"]
                if replace:
                    if restore:
                        if not installed_info["patched"] or installed_info["signers"] != [local_signer]:
                            raise WorkflowError("当前应用不是本工作流签名的修补版，拒绝自动卸载。")
                        if not self.args.replace_patched:
                            raise WorkflowError("恢复原版会清除哔哩哔哩本地数据；确认后添加 --replace-patched。")
                    else:
                        if installed_info["patched"]:
                            raise WorkflowError("当前修补版使用不同签名；请恢复其私钥，不会自动卸载。")
                        if not self.args.replace_original:
                            raise WorkflowError("首次安装需要卸载原版，哔哩哔哩本地数据会丢失；确认后添加 --replace-original。")
                        recovery = self.backup(installed)
                        state["recovery_original"] = self.record(recovery)
                        write_json(self.local / "prepared.json", state)
                        original = recovery
        try:
            # Every validation and original backup precedes the sole destructive command.
            if replace:
                print("正在卸载哔哩哔哩（仅此应用）；其本地数据将被清除。", flush=True)
                result = self.adb_run("uninstall", PACKAGE)
                if "Success" not in result:
                    raise WorkflowError(f"卸载未成功，已停止：{result.strip()}")
            result = self.adb_run("install", "-r", target)
            if "Success" not in result:
                raise WorkflowError(result.strip())
        except WorkflowError as error:
            raise WorkflowError(
                f"安装失败：{error}\n原版备份仍在：{original}\n"
                "可运行 python3 tools/bili.py restore（沿用 --adb/--serial/--adb-port 参数）；"
                "若修补版仍在，恢复需显式添加 --replace-patched 并清除该应用数据。"
            ) from error
        print("已恢复原版哔哩哔哩。" if restore else "修补版哔哩哔哩已安装。请在手机上打开并验证首页隐藏、搜索及播放。")
        if paths and not replace:
            print("本次使用同签名覆盖安装，未卸载应用。")


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    for name in ("doctor", "prepare", "install", "restore"):
        command = commands.add_parser(name)
        command.add_argument("--sdk", help="Android SDK 路径（默认 ANDROID_HOME / macOS 常规路径）")
        command.add_argument("--java-home", help="JDK 21 根目录")
        command.add_argument("--adb", help="adb 可执行文件路径")
        command.add_argument("--serial", default=os.getenv("ANDROID_SERIAL"), help="目标 adb 设备序列号")
        command.add_argument("--adb-port", type=int, help="adb server 端口，默认 5037；支持保存的 doctor 设置")
        if name == "prepare":
            command.add_argument("--original-apk", help="完整原版 APK；省略则从设备提取")
        if name == "install":
            command.add_argument("--replace-original", action="store_true", help="允许首次卸载原版；会丢失哔哩哔哩本地数据")
        if name == "restore":
            command.add_argument("--replace-patched", action="store_true", help="允许卸载本地签名的修补版并恢复备份；会清除该应用数据")
    return result


def main():
    os.umask(0o077)
    args = parser().parse_args()
    try:
        workflow = Workflow(args)
        with (workflow.local / "workflow.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise WorkflowError("另一个工作流正在运行；请等待其完成后重试。") from error
            if args.command == "restore":
                workflow.install(restore=True)
            else:
                getattr(workflow, args.command)()
        return 0
    except (WorkflowError, OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断；原版备份和签名私钥已保留。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
