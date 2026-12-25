from nexus.platform.events import EventData


class TeamRenamed(EventData, type="test.renamed.v1", topic="nexus.platform"):
    name: str
