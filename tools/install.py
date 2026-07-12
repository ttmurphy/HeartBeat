from pathlib import Path

import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

try:
    import jsonc
except ModuleNotFoundError as e:
    raise ImportError(
        "Missing dependency 'json-with-comments' (imported as 'jsonc').\n"
        f"Install it with:\n  {sys.executable} -m pip install json-with-comments\n"
        "Or add it to your project's requirements."
    ) from e

from configure import configure_ocr_model


working_dir = Path(__file__).parent.parent.resolve()
install_path = working_dir / Path("install")
version = len(sys.argv) > 1 and sys.argv[1] or "v0.0.1"

# Windows 发布包使用官方嵌入式 Python，避免用户额外安装运行环境。
PYTHON_EMBED_VERSION = "3.12.10"
PYTHON_EMBED_ABI = "312"

# the first parameter is self name
if sys.argv.__len__() < 4:
    print("Usage: python install.py <version> <os> <arch>")
    print("Example: python install.py v1.0.0 win x86_64")
    sys.exit(1)

os_name = sys.argv[2]
arch = sys.argv[3]


def get_dotnet_platform_tag():
    """自动检测当前平台并返回对应的dotnet平台标签"""
    if os_name == "win" and arch == "x86_64":
        platform_tag = "win-x64"
    elif os_name == "win" and arch == "aarch64":
        platform_tag = "win-arm64"
    elif os_name == "macos" and arch == "x86_64":
        platform_tag = "osx-x64"
    elif os_name == "macos" and arch == "aarch64":
        platform_tag = "osx-arm64"
    elif os_name == "linux" and arch == "x86_64":
        platform_tag = "linux-x64"
    elif os_name == "linux" and arch == "aarch64":
        platform_tag = "linux-arm64"
    else:
        print("Unsupported OS or architecture.")
        print("available parameters:")
        print("version: e.g., v1.0.0")
        print("os: [win, macos, linux, android]")
        print("arch: [aarch64, x86_64]")
        sys.exit(1)

    return platform_tag


def install_deps():
    if not (working_dir / "deps" / "bin").exists():
        print('Please download the MaaFramework to "deps" first.')
        print('请先下载 MaaFramework 到 "deps"。')
        sys.exit(1)

    if os_name == "android":
        shutil.copytree(
            working_dir / "deps" / "bin",
            install_path,
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "share" / "MaaAgentBinary",
            install_path / "MaaAgentBinary",
            dirs_exist_ok=True,
        )
    else:
        shutil.copytree(
            working_dir / "deps" / "bin",
            install_path / "runtimes" / get_dotnet_platform_tag() / "native",
            ignore=shutil.ignore_patterns(
                "*MaaDbgControlUnit*",
                "*MaaThriftControlUnit*",
                "*MaaRpc*",
                "*MaaHttp*",
                "plugins",
                "*.node",
                "*MaaPiCli*",
            ),
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "share" / "MaaAgentBinary",
            install_path / "libs" / "MaaAgentBinary",
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "bin" / "plugins",
            install_path / "plugins" / get_dotnet_platform_tag(),
            dirs_exist_ok=True,
        )



def install_resource():

    configure_ocr_model()

    shutil.copytree(
        working_dir / "assets" / "resource",
        install_path / "resource",
        dirs_exist_ok=True,
    )
    shutil.copy2(
        working_dir / "assets" / "interface.json",
        install_path,
    )

    with open(install_path / "interface.json", "r", encoding="utf-8") as f:
        interface = jsonc.load(f)

    interface["version"] = version
    # 发布包的 interface.json 位于程序根目录，Agent 也复制到根目录下的 agent/。
    # 源码调试时 interface.json 位于 assets/，因此不能直接修改源码中的相对路径。
    interface["agent"]["child_args"] = ["./agent/main.py"]
    if os_name == "win":
        # Windows 发布包始终使用随包提供的解释器，不依赖系统 PATH。
        interface["agent"]["child_exec"] = "./python/python.exe"

    with open(install_path / "interface.json", "w", encoding="utf-8") as f:
        jsonc.dump(interface, f, ensure_ascii=False, indent=4)


def install_chores():
    """复制发布说明，并将 Windows UI 启动程序改为项目名称。"""
    shutil.copy2(
        working_dir / "README.md",
        install_path,
    )
    shutil.copy2(
        working_dir / "LICENSE",
        install_path,
    )

    if os_name == "win":
        source_executable = install_path / "MFAAvalonia.exe"
        target_executable = install_path / "MaaXTXL.exe"
        source_assembly = install_path / "MFAAvalonia.dll"
        target_assembly = install_path / "MaaXTXL.UI.dll"
        launcher_assembly = (
            working_dir
            / "launcher"
            / "bin"
            / "Release"
            / "net10.0"
            / "MaaXTXL.Launcher.dll"
        )
        if not source_executable.exists():
            raise FileNotFoundError(
                f"MFAAvalonia launcher not found: {source_executable}"
            )
        if not source_assembly.exists() or not launcher_assembly.exists():
            raise FileNotFoundError(
                "MFAAvalonia UI or MaaXTXL launcher assembly is missing."
            )

        # Apphost 仍加载 MFAAvalonia.dll；包装层先连接 MuMu ADB，再加载真实 UI。
        source_assembly.replace(target_assembly)
        shutil.copy2(launcher_assembly, source_assembly)
        source_executable.replace(target_executable)


def install_agent():
    shutil.copytree(
        working_dir / "agent",
        install_path / "agent",
        dirs_exist_ok=True,
    )


def install_python_runtime():
    """下载 Windows 嵌入式 Python，并安装 Agent 所需的目标架构 Wheel。"""

    if os_name != "win":
        return

    python_arch = "amd64" if arch == "x86_64" else "arm64"
    pip_platform = "win_amd64" if arch == "x86_64" else "win_arm64"
    archive_name = f"python-{PYTHON_EMBED_VERSION}-embed-{python_arch}.zip"
    download_url = (
        f"https://www.python.org/ftp/python/{PYTHON_EMBED_VERSION}/{archive_name}"
    )
    runtime_path = install_path / "python"

    with tempfile.TemporaryDirectory() as temp_dir:
        archive_path = Path(temp_dir) / archive_name
        print(f"Downloading embedded Python from {download_url}")
        urllib.request.urlretrieve(download_url, archive_path)

        runtime_path.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(runtime_path)

    # 直接启用 site 会读取目标电脑的用户级包；显式加入包内目录以保持环境隔离。
    pth_path = runtime_path / f"python{PYTHON_EMBED_ABI}._pth"
    pth_lines = pth_path.read_text(encoding="utf-8").splitlines()
    if "Lib/site-packages" not in pth_lines:
        pth_lines.append("Lib/site-packages")
    pth_path.write_text(
        "\n".join(pth_lines) + "\n",
        encoding="utf-8",
    )

    site_packages = runtime_path / "Lib" / "site-packages"
    requirements_path = working_dir / "agent" / "requirements.txt"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--platform",
            pip_platform,
            "--python-version",
            "3.12",
            "--implementation",
            "cp",
            "--abi",
            "cp312",
            "--target",
            str(site_packages),
            "--no-compile",
            "--requirement",
            str(requirements_path),
        ],
        check=True,
    )


if __name__ == "__main__":
    install_deps()
    install_python_runtime()
    install_resource()
    install_chores()
    install_agent()

    print(f"Install to {install_path} successfully.")
