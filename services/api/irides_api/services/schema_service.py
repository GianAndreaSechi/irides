from typing import List, Optional

from irides_core.db.catalog import Catalog
from irides_core.config.config_service import ConfigService
from irides_core.db.manager import ConnectorManager
from irides_core.db.models import Schema


class SchemaService:
    def __init__(self, config_service: ConfigService, connector_manager: ConnectorManager):
        self.config_service = config_service
        self.connector_manager = connector_manager
        self.catalog = Catalog(config_service=config_service)

    def list_schemas(
        self,
        config_name: Optional[str] = None,
        instance_name: Optional[str] = None,
        no_cache: bool = False,
    ) -> List[Schema]:
        return self.catalog.schemas(
            config_name=config_name, instance_name=instance_name, no_cache=no_cache
        )