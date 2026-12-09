"""Export only application sources, never local settings, chats, or model data."""
from pathlib import Path
import hashlib
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / 'dist'
PREFIX = 'Ollama_server'


def source_files():
    excluded = {'smoke_test.py', 'run_launcher.py'}
    files = [p for p in ROOT.glob('*.py') if p.name not in excluded]
    files += [ROOT / p for p in ('requirements-desktop.txt', 'Ollama_server.command',
                                'Ollama_server', 'packaging/build_server.py',
                                'docs/Ollama_server.md', 'CHAT/__init__.py',
                                'CHAT/serve_ollama_say.py', 'CHAT/ollama-say.html',
                                'CHAT/ollama_say_local_web_app.html')]
    files += [p for p in (ROOT / 'Icon').rglob('*') if p.is_file()]
    return sorted(files)


def main():
    OUTPUT.mkdir(exist_ok=True)
    files = source_files()
    mac = OUTPUT / 'Ollama_server-macOS-source.zip'
    arch = OUTPUT / 'Ollama_server-ArchLinux-source.tar.gz'
    with zipfile.ZipFile(mac, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            info = zipfile.ZipInfo(f'{PREFIX}/{path.relative_to(ROOT).as_posix()}')
            info.create_system = 3
            info.external_attr = (0o100755 if path.name in ('Ollama_server', 'Ollama_server.command') else 0o100644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    with tarfile.open(arch, 'w:gz') as archive:
        for path in files:
            info = archive.gettarinfo(str(path), f'{PREFIX}/{path.relative_to(ROOT).as_posix()}')
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            info.mode = 0o755 if path.name in ('Ollama_server', 'Ollama_server.command') else 0o644
            with path.open('rb') as stream:
                archive.addfile(info, stream)
    for path in (mac, arch):
        print(f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}')


if __name__ == '__main__':
    main()
