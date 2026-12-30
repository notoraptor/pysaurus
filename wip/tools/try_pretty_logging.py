import logging
import pprint

from wip.tools.prettylogging import PrettyLogging


def main():
    print(logging.getLevelName(logging.root.level))
    logging.basicConfig(level=logging.DEBUG)
    print(logging.getLevelName(logging.root.level))
    # Root-logger calls are the point of this demo script.
    logging.debug("hello")  # noqa: LOG015
    logging.info("hello")  # noqa: LOG015
    logging.warning("hello")  # noqa: LOG015

    PrettyLogging.debug("Hello", "world", 12)
    PrettyLogging.debug("hello")
    PrettyLogging.info("hello")
    PrettyLogging.warning("hello")

    d = {f"hello world {i}": f"I am the number {i}" for i in range(10)}
    PrettyLogging.debug(pprint.pformat(d))
    PrettyLogging.log("Hello, hello !!!")
    PrettyLogging.log(pprint.pformat(d))
    print(PrettyLogging.format(pprint.pformat(d)))


if __name__ == "__main__":
    main()
