import sys

if len(sys.argv) > 1 and sys.argv[1] == "status":  # no GTK: Plasma's widget reads `status --json`
    from .survey import main as status_main
    sys.exit(status_main(sys.argv[2:]))

from .application import main  # noqa: E402

sys.exit(main())
