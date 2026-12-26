# -*- coding: utf-8 -*-
"""Allow running YanZhiTi via ``python -m yanzhiti``."""
from .cli.main import cli

if __name__ == "__main__":
    cli()  # pylint: disable=no-value-for-parameter
