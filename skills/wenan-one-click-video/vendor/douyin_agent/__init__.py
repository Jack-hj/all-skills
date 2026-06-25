from .scripts.config import log
from .scripts.upload import main as upload_main
from .scripts.analytics import main as analytics_main
from .scripts.multi_publish import main as multi_publish_main

__version__ = "2.0.0"
__all__ = ["upload_main", "analytics_main", "multi_publish_main"]
