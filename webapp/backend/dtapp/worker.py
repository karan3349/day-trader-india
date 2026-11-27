"""The scheduler process: `python -m dtapp.worker`. Runs 09:15 IST jobs on trading days. Not started by the web server."""
from . import config
from .scheduler import Scheduler
from .services import App


def main():
    settings = config.load()
    app = App(settings)
    if settings.demo:
        print("Demo mode: the scheduler is disabled (the demo clock is fixed). Use the Refresh buttons.", flush=True)
        return
    print("scheduler started (IST). Jobs: daily scan 09:15, news, monitor, ORB from the first complete range.", flush=True)
    Scheduler(app).loop()


if __name__ == "__main__":
    main()
