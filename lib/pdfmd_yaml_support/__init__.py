"""One YAML backend for core and feature packages, preferring installed PyYAML."""


def load_yaml():
    """Use installed yaml, then the private pure-Python copy; None means a broken install."""
    try:
        import yaml
    except ImportError:
        try:
            import pdfmd_yaml as yaml
        except ImportError:
            return None
    return yaml


yaml = load_yaml()


def safe_load_settings(backend, stream):
    """Keep a decimal integer beyond Python's conversion limit as text.

    A settings reader can diagnose the value while preserving the other
    YAML entries. Do not change the backend's loader or the interpreter limit.
    A file nested deeper than the parser can follow is an error of the file, a `YAMLError`.
    """
    class SettingsLoader(backend.SafeLoader):
        def construct_checked_int(self, node):
            try:
                return self.construct_yaml_int(node)
            except ValueError:
                text = self.construct_scalar(node)
                digits = text.removeprefix("+").removeprefix("-").replace("_", "")
                if digits.isascii() and digits.isdecimal():
                    return text
                raise

        def construct_checked_timestamp(self, node):
            try:
                return self.construct_yaml_timestamp(node)
            except (ValueError, OverflowError):
                return self.construct_scalar(node)

    SettingsLoader.add_constructor("tag:yaml.org,2002:int", SettingsLoader.construct_checked_int)
    SettingsLoader.add_constructor("tag:yaml.org,2002:timestamp", SettingsLoader.construct_checked_timestamp)
    try:
        return backend.load(stream, Loader=SettingsLoader)
    except RecursionError:
        raise backend.YAMLError("it is nested too deeply") from None


def description(backend) -> str:
    """Describe the backend actually used, without probing unrelated installed modules."""
    if backend is None:
        return 'unavailable (installation is incomplete)'
    source = 'bundled' if backend.__name__ == 'pdfmd_yaml' else 'installed'
    engine = 'LibYAML' if getattr(backend, '__with_libyaml__', False) else 'pure Python'
    return f'{source} PyYAML {backend.__version__} ({engine})'
