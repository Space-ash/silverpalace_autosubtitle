import sys

if __name__ == "__main__":
    if sys.argv[1:] == ["--prepare-tutorial"]:
        from spas.startup import request_tutorial

        request_tutorial()
        sys.exit(0)
    if sys.argv[1:2] == ["--self-check"]:
        from spas.self_check import run

        sys.exit(run(sys.argv[2:]))
    from spas.app import main

    sys.exit(main())
