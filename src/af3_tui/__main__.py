"""Launch the interface, or explicitly opt into command-line submission."""
import sys


def main():
    if len(sys.argv) == 1:
        from af3_tui.app import main as tui_main
        return tui_main()
    if sys.argv[1] == "submit":
        from af3_tui.cli import main as cli_main
        return cli_main()
    print(
        "Usage: af3-tui\n"
        "       af3-tui submit --json INPUT.json [options]\n"
        "Run af3-tui submit --help for submission options.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
