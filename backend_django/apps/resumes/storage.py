from django.core.files.storage import FileSystemStorage

from storages.backends.azure_storage import AzureStorage


class PrivateFileSystemStorage(FileSystemStorage):
    """Local private storage: files are served only through authenticated views."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("base_url", None)
        kwargs.setdefault("file_permissions_mode", 0o600)
        kwargs.setdefault("directory_permissions_mode", 0o700)
        super().__init__(*args, **kwargs)

    def url(self, name):
        raise NotImplementedError("Private resume files do not have public URLs.")


class PrivateAzureStorage(AzureStorage):
    """Azure Blob storage backend for a private container, without URL exposure."""

    def url(self, name):
        raise NotImplementedError("Private resume files do not have public URLs.")
