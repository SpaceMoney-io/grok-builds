class PhotoToPrintError(Exception):
    """Expected failure the API can show to the person running the app."""

    status = 400


class NeedsConfirmation(PhotoToPrintError):
    status = 409

    def __init__(self, names: list[str]):
        self.names = list(names)
        listed = ", ".join(self.names) if self.names else "the dimensions"
        super().__init__(
            "Confirm or edit these dimensions before building: "
            f"{listed}. Pass --yes to build from the estimates anyway."
        )


class GrokError(PhotoToPrintError):
    status = 502


class BuildError(PhotoToPrintError):
    status = 422


class ConfigError(PhotoToPrintError):
    status = 500
