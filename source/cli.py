"""Shim de compatibilidade do CLI.

O código de verdade vive em ``autoagent.cli_main`` (para poder ser empacotado e
instalado como console script). Este arquivo mantém ``python cli.py ...``
funcionando — é o comando usado pelo ``AutoAgent.bat`` (identificador interno) e pela documentação.
"""

import sys

from autoagent.cli_main import main

if __name__ == "__main__":
    sys.exit(main())
