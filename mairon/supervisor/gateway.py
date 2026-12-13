"""In-process composition for fixtures, not a deployable HTTPS service."""


class FixtureGateway:
    def __init__(self, bridge, hosts):
        self.bridge, self.hosts = bridge, hosts
