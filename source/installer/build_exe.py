"""Empacota o instalador num .exe único (launcher .NET + pacote embutido).

O IExpress desta build do Windows falha mesmo com configuração mínima, então o
caminho é compilar um launcher C# com o `csc` do .NET Framework: o pacote vai
embutido como recurso, o .exe extrai para %TEMP%, chama o instalador gráfico e
limpa tudo ao sair.

Uso:
    python installer/build_exe.py
    python installer/build_exe.py --sem-build

Saída:
    dist\\Climo-Setup-<versao>.exe
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DIST = RAIZ / "dist"


def _encontrar_csc() -> Path | None:
    candidatos = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    no_path = shutil.which("csc.exe") or shutil.which("csc")
    if no_path:
        candidatos.append(Path(no_path))
    for cand in candidatos:
        if cand.is_file():
            return cand
    return None

FORNECEDOR = "Isaque de Medeiros Pinto"
CNPJ = "69.410.752/0001-27"
SITE = "https://isaque-medeiros.github.io/Gemini-Integration-Projetc/"
GITHUB = "https://github.com/Isaque-Medeiros/Gemini-Integration-Projetc"
CONTATO = "medeirosisaque765@gmail.com"

ASSEMBLY_INFO = r"""
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Climo Setup")]
[assembly: AssemblyDescription("Instalador do Climo - Auto Agent para Windows")]
[assembly: AssemblyCompany("@@FORNECEDOR@@")]
[assembly: AssemblyProduct("Climo")]
[assembly: AssemblyCopyright("Copyright (c) 2026 @@FORNECEDOR@@ - CNPJ @@CNPJ@@")]
[assembly: AssemblyTrademark("Climo")]
[assembly: AssemblyCulture("")]
[assembly: AssemblyVersion("@@VERSAO4@@")]
[assembly: AssemblyFileVersion("@@VERSAO4@@")]
[assembly: AssemblyInformationalVersion("@@VERSAO@@")]
[assembly: ComVisible(false)]
[assembly: AssemblyMetadata("Fornecedor", "@@FORNECEDOR@@")]
[assembly: AssemblyMetadata("CNPJ", "@@CNPJ@@")]
[assembly: AssemblyMetadata("Site", "@@SITE@@")]
[assembly: AssemblyMetadata("GitHub", "@@GITHUB@@")]
[assembly: AssemblyMetadata("Contato", "@@CONTATO@@")]
"""

LAUNCHER = r"""
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        string destino = Path.Combine(
            Path.GetTempPath(),
            "ClimoSetup_" + Guid.NewGuid().ToString("N").Substring(0, 8));

        try
        {
            Directory.CreateDirectory(destino);
            using (Stream pacote = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
            {
                if (pacote == null) throw new InvalidOperationException("pacote embutido nao encontrado");
                using (var zip = new ZipArchive(pacote, ZipArchiveMode.Read))
                {
                    zip.ExtractToDirectory(destino);
                }
            }

            string script = Path.Combine(destino, "installer", "AutoAgent-Setup.ps1");
            if (!File.Exists(script)) throw new FileNotFoundException("AutoAgent-Setup.ps1 nao encontrado", script);

            string extra = args.Length > 0 ? " " + string.Join(" ", args) : "";
            var info = new ProcessStartInfo(
                "powershell.exe",
                "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"" + script + "\"" + extra);
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.WorkingDirectory = destino;

            using (Process processo = Process.Start(info))
            {
                if (processo != null) processo.WaitForExit();
            }
        }
        catch (Exception erro)
        {
            MessageBox.Show(
                "Nao foi possivel iniciar o instalador:\n\n" + erro.Message,
                "Climo",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error);
        }
        finally
        {
            try
            {
                System.Threading.Thread.Sleep(1500); // espera o instalador soltar os arquivos
                Directory.Delete(destino, true);
            }
            catch
            {
                // pasta temporaria pode ficar: nao e fatal
            }
        }
    }
}
"""


def versao() -> str:
    texto = (RAIZ / "autoagent" / "__init__.py").read_text(encoding="utf-8")
    achado = re.search(r'__version__\s*=\s*"([0-9.]+)"', texto)
    if not achado:
        raise SystemExit("ERRO: __version__ não encontrado")
    return achado.group(1)


def _build_ps1() -> None:
    resultado = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(RAIZ / "installer" / "build.ps1")],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )
    if resultado.returncode != 0:
        raise SystemExit("ERRO: build.ps1 falhou\n" + (resultado.stdout or "") + (resultado.stderr or ""))


def _zipar(pacote: Path) -> Path:
    destino = DIST / "payload.zip"
    if destino.exists():
        destino.unlink()
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for arquivo in sorted(pacote.rglob("*")):
            if arquivo.is_file():
                z.write(arquivo, arquivo.relative_to(pacote).as_posix())
    return destino


def _icone() -> Path | None:
    """Usa o icone oficial da marca; gera um fallback simples sem ele."""
    oficial = RAIZ / "installer" / "Climo.ico"
    if oficial.exists():
        return oficial

    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None

    destino = DIST / "climo.ico"
    tamanhos = [(16, 16), (32, 32), (48, 48), (256, 256)]
    imagens = []
    for largura, altura in tamanhos:
        img = Image.new("RGBA", (largura, altura), (0, 0, 0, 0))
        desenho = ImageDraw.Draw(img)
        raio = max(2, largura // 5)
        desenho.rounded_rectangle([0, 0, largura - 1, altura - 1], radius=raio, fill=(10, 92, 255, 255))
        box = [largura * 0.26, altura * 0.26, largura * 0.74, altura * 0.74]
        desenho.arc(box, start=30, end=330, fill=(255, 255, 255, 255), width=max(1, largura // 9))
        imagens.append(img)
    imagens[0].save(destino, format="ICO", sizes=tamanhos)
    return destino


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gera o instalador .exe único")
    parser.add_argument("--sem-build", action="store_true", help="reaproveita dist existente")
    args = parser.parse_args(argv)

    csc_path = _encontrar_csc()
    if csc_path is None:
        raise SystemExit("ERRO: csc.exe (.NET Framework 4) não encontrado.")

    ver = versao()
    pacote = DIST / f"Climo-{ver}"
    if not args.sem_build or not pacote.exists():
        print("  montando pacote...")
        _build_ps1()
    if not (pacote / "installer" / "AutoAgent-Setup.ps1").exists():
        raise SystemExit("ERRO: AutoAgent-Setup.ps1 não está no pacote")

    payload = _zipar(pacote)
    print(f"  payload: {payload.stat().st_size / 1024:.0f} KB")

    fonte = DIST / "launcher.cs"
    fonte.write_text(LAUNCHER, encoding="utf-8")

    versao4 = ver if ver.count(".") == 3 else ver + ".0"
    assembly = (
        ASSEMBLY_INFO.replace("@@FORNECEDOR@@", FORNECEDOR)
        .replace("@@CNPJ@@", CNPJ)
        .replace("@@SITE@@", SITE)
        .replace("@@GITHUB@@", GITHUB)
        .replace("@@CONTATO@@", CONTATO)
        .replace("@@VERSAO4@@", versao4)
        .replace("@@VERSAO@@", ver)
    )
    assembly_path = DIST / "AssemblyInfo.cs"
    assembly_path.write_text(assembly, encoding="utf-8")

    manifest = RAIZ / "installer" / "launcher.manifest"

    destino = DIST / f"Climo-Setup-{ver}.exe"
    if destino.exists():
        destino.unlink()

    comando = [
        str(csc_path),
        "/nologo",
        "/target:winexe",
        "/optimize+",
        f"/out:{destino}",
        f"/resource:{payload},payload.zip",
        "/r:System.IO.Compression.dll",
        "/r:System.IO.Compression.FileSystem.dll",
        "/r:System.Windows.Forms.dll",
        "/r:System.Drawing.dll",
    ]
    icone = _icone()
    if icone:
        comando.append(f"/win32icon:{icone}")
    if manifest.exists():
        comando.append(f"/win32manifest:{manifest}")
    comando.extend([str(fonte), str(assembly_path)])

    print("  compilando launcher...")
    resultado = subprocess.run(comando, capture_output=True, text=True, timeout=300)
    if resultado.returncode != 0 or not destino.exists():
        print(resultado.stdout or "")
        print(resultado.stderr or "")
        raise SystemExit("ERRO: compilação falhou")

    print(f"  OK: {destino} ({destino.stat().st_size / 1024:.0f} KB)")
    print(f"  sha256: {_sha256(destino)}")
    return 0


def _sha256(caminho: Path) -> str:
    digest = hashlib.sha256()
    with caminho.open("rb") as fh:
        for bloco in iter(lambda: fh.read(1 << 20), b""):
            digest.update(bloco)
    return digest.hexdigest()


if __name__ == "__main__":
    sys.exit(main())
