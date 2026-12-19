from typing import List, Optional

from irides_core.db.catalog import Catalog
from irides_core.config.config_service import ConfigService
from irides_core.db.manager import ConnectorManager
from irides_core.db.models import Instance


class InstanceService:
    def __init__(self, config_service: ConfigService, connector_manager: ConnectorManager):
        self.config_service = config_service
        self.connector_manager = connector_manager
        self.catalog = Catalog(config_service=config_service)

    def list_instances(
        self, config_names: Optional[List[str]] = None, no_cache: bool = False
    ) -> List[Instance]:
        return self.catalog.instances(target=config_names, no_cache=no_cache)
