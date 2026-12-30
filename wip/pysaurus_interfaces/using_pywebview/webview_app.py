import logging

from pysaurus.core.informer import Information
from wip.pysaurus_interfaces.using_pywebview.webview_server import WebviewServer

logger = logging.getLogger(__name__)


def main():
    with Information():
        # Configure logging
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )

        # Create and start the server
        server = WebviewServer(port=8000)
        try:
            server.start()
        except KeyboardInterrupt:
            logger.info("Shutting down...")
        finally:
            server.stop()


if __name__ == "__main__":
    main()
