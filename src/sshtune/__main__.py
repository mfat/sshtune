import sys


def _main() -> int:
    if sys.argv[1:2] == ["check"]:
        # Headless: never loads GTK.
        from .cli import main

        return main(sys.argv[2:])
    if sys.argv[1:2] == ["lint"]:
        from .cli import lint_main

        return lint_main(sys.argv[2:])
    from .app import main

    return main()


sys.exit(_main())
