"""Process `api`: serves the console, scripts and workloads."""

from nexus.gateway.process import run


def main() -> None:
    run("api")


if __name__ == "__main__":
    main()
