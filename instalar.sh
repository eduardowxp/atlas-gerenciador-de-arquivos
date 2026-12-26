#!/usr/bin/env bash
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
silica=${SILICA_DIR:-"$base/../estetica1/silica-4.0"}
data=${XDG_DATA_HOME:-"$HOME/.local/share"}
venv="$base/.venv"
test -f "$silica/pyproject.toml" || { echo "Defina SILICA_DIR para localizar o Sílica 4.0." >&2; exit 1; }
/usr/bin/python3 -I -c "import dbus" || { echo "Instale python3-dbus para a montagem de discos." >&2; exit 1; }
/usr/bin/python3 -I -c "from gi.repository import Gio" || echo "Instale python3-gi e gvfs para restaurar itens da lixeira." >&2
/usr/bin/python3 -I -c 'import ctypes; ctypes.CDLL("libseccomp.so.2")' || echo "Instale libseccomp2 para as prévias locais." >&2
/usr/bin/python3 -I -c 'from PIL import Image' || echo "Instale python3-pil para as miniaturas." >&2
/usr/bin/python3 -I -c 'import mutagen' || echo "Instale python3-mutagen para consultar a duração do áudio." >&2
test -x /usr/bin/heif-thumbnailer || echo "Instale heif-thumbnailer para exibir miniaturas AVIF."
command -v 7zz >/dev/null || command -v 7z >/dev/null || echo "Instale 7-Zip para abrir compactados protegidos por senha." >&2
command -v ffmpegthumbnailer >/dev/null || echo "Instale ffmpegthumbnailer para exibir miniaturas de vídeo." >&2
if [[ ! -x "$venv/bin/python" ]]; then
    python3 -m venv "$venv"
fi
"$venv/bin/python" -m pip install --disable-pip-version-check --timeout 90 -e "$silica"
(cd "$base"; "$venv/bin/python" -E -s -c 'import atlas')
mkdir -p "$HOME/.local/bin" "$data/applications" "$data/icons/hicolor/scalable/apps"
install -m644 "$base/atlas.svg" "$data/icons/hicolor/scalable/apps/atlas.svg"
{
    echo '#!/usr/bin/env bash'
    printf 'exec %q -E -s %q "$@"\n' "$venv/bin/python" "$base/iniciar.py"
} > "$HOME/.local/bin/atlas"
chmod 755 "$HOME/.local/bin/atlas"
cat > "$data/applications/atlas.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Atlas
GenericName=Gerenciador de arquivos
Comment=Pastas, volumes e cópia verificada
Exec="$HOME/.local/bin/atlas" %f
Icon=$data/icons/hicolor/scalable/apps/atlas.svg
Terminal=false
Categories=System;FileManager;
MimeType=inode/directory;
EOF
echo "Atlas instalado no menu de aplicativos."
