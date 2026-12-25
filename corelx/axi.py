"""Agent-oriented AXI entry point. The legacy JSON CLI remains unchanged."""
import sys


def version():
    from importlib.metadata import PackageNotFoundError, version as installed
    try:
        return installed("corelx")
    except PackageNotFoundError:
        from pathlib import Path
        import tomllib
        with (Path(__file__).parents[1] / "pyproject.toml").open("rb") as f:
            return tomllib.load(f)["project"]["version"]


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv in (["--version"], ["-v"], ["-V"]):
        print(version())
        return 0
    from .axi_commands import run
    return run(argv)


if __name__ == "__main__":
    sys.exit(main())
