"""Build Ollama_server on the target OS (PyInstaller cannot cross-compile)."""
from pathlib import Path
import importlib
import os
import platform
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent
NAME = 'Ollama_server'


def main():
    for module in ('PyInstaller', 'tkinter', 'markdown_it', 'PIL', 'matplotlib', 'fitz', 'docx'):
        importlib.import_module(module)
    system = platform.system()
    if system not in ('Windows', 'Darwin', 'Linux'):
        raise SystemExit(f'Unsupported build OS: {system}')
    output = ROOT / 'dist' / system.lower()
    work = ROOT / '.data' / 'build-server' / system.lower()
    work.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
               '--name', NAME, '--distpath', str(output), '--workpath', str(work),
               '--specpath', str(work)]
    if system == 'Darwin':
        command += ['--windowed', '--onedir', '--osx-bundle-identifier',
                    'com.shoutjoy.ollamaserver']
    else:
        command += ['--onefile']
        if system == 'Windows':
            command += ['--windowed', '--icon', str(ROOT / 'Icon' / 'Ollama.png')]
    for source, destination in [('Icon', 'Icon'),
                                ('CHAT/ollama-say.html', 'CHAT'),
                                ('CHAT/ollama_say_local_web_app.html', 'CHAT')]:
        command += ['--add-data', f'{ROOT / source}{os.pathsep}{destination}']
    command.append(str(ROOT / 'app.py'))
    subprocess.run(command, cwd=ROOT, check=True)
    artifact = output / (NAME + ('.exe' if system == 'Windows' else '.app' if system == 'Darwin' else ''))
    if system == 'Windows':
        if not 0 < artifact.stat().st_size < 100 * 1024 * 1024:
            raise RuntimeError('EXE must be nonempty and smaller than 100 MB.')
        with artifact.open('rb') as executable:
            if executable.read(2) != b'MZ':
                raise RuntimeError('Build output is not a Windows executable.')
        destination = ROOT / (NAME + '.exe')
        staged = destination.with_suffix('.exe.pending')
        shutil.copy2(artifact, staged)
        staged.replace(destination)
        print(f'Updated: {destination}')
    if system == 'Darwin':
        subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(artifact)], check=True)
        subprocess.run(['codesign', '--verify', '--deep', '--strict', str(artifact)], check=True)
    print(f'Built: {artifact}')
    print(f'Architecture: {platform.machine()}')


if __name__ == '__main__':
    main()
