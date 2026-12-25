"""Build a standalone offline album for previews that cannot load sibling files."""
import base64
from pathlib import Path
import re
import subprocess
import sys
import zipfile


def build(dest):
    template = Path(__file__).with_name('gallery.html').read_text(encoding='utf-8')
    names = re.findall(r'data-shot="([a-z]+)"', template)
    if len(set(names)) != 11:
        raise ValueError('相册需要 11 张不同的样片')

    def embed(match):
        name = match.group(1)
        encoded = subprocess.check_output([
            'ffmpeg', '-v', 'error', '-i', str(dest / (name + '.png')),
            '-frames:v', '1', '-c:v', 'libwebp', '-quality', '86', '-f', 'image2pipe', '-'
        ])
        if int.from_bytes(encoded[4:8], "little") != len(encoded) - 8:
            raise ValueError(f"{name} WebP 文件长度无效")
        return f'data-shot="{name}" src="data:image/webp;base64,{base64.b64encode(encoded).decode()}"'

    html = re.sub(r'data-shot="([a-z]+)"', embed, template)
    (dest / 'index.html').write_text(html, encoding='utf-8')
    # Keep the numerical test inputs lossless, independently of the embedded previews.
    package = dest / 'Unity-glass.zip'
    with zipfile.ZipFile(package.with_suffix('.tmp'), 'w') as archive:
        for name in names:
            for ext in ('.png', '.json'):
                archive.write(dest / (name + ext), name + ext)
        for file in ('index.html', 'geometry.json', 'stereo_truth.json'):
            archive.write(dest / file, file, compress_type=zipfile.ZIP_DEFLATED)
    package.with_suffix('.tmp').replace(package)


if __name__ == '__main__':
    build(Path(sys.argv[1]))
