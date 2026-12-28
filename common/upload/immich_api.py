#!/usr/bin/env python3
"""
Immich REST API client for platform tagging.

Provides tag management and album/asset discovery needed for post-upload
platform tagging. API contract is validated by standalone/test_immich_api.py.

This is a production client extracted from the test client patterns.
"""

import logging
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Set

import requests

logger = logging.getLogger(__name__)

# Largest page the metadata search accepts
SEARCH_PAGE_SIZE = 1000

# Assets tagged per request; one request for a whole album can time out
TAG_BATCH_SIZE = 500

# Files checked per request, and assets added to an album per request
CHECK_BATCH_SIZE = 500

# Default platform tag colors (match standalone/test_immich_api.py PLATFORM_TAGS)
DEFAULT_PLATFORM_COLORS: Dict[str, str] = {
    "Google": "#34A853",
    "Instagram": "#C13584",
    "Snapchat": "#FFFC00",
    "Discord": "#5865F2",
    "iMessage": "#0A84FF",
}


class ImmichAPIError(Exception):
    """Exception raised for Immich API errors."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class ExistingAsset(NamedTuple):
    """An asset that Immich has for a checksum."""

    id: str
    is_trashed: bool


class ImmichAPIClient:
    """Immich REST API client for tag and album operations.

    Provides the subset of Immich API needed for platform tagging:
    - Tag CRUD (list, create, update, find by name)
    - Bulk tag assignment to assets
    - Album lookup and asset discovery

    API contract validated by standalone/test_immich_api.py.
    """

    def __init__(
        self,
        url: str,
        api_key: str,
        timeout: int = 30,
    ):
        """Initialize client with server URL and API key.

        Args:
            url: Immich server URL (e.g., https://immich.local or https://immich.local/api)
            api_key: Immich API key
            timeout: Default request timeout in seconds
        """
        # Normalize URL - ensure it ends with /api
        url = url.rstrip("/")
        if not url.endswith("/api"):
            url = f"{url}/api"
        self.url = url
        self.headers = {
            "x-api-key": api_key,
            "Content-Type": "application/json",
        }
        self.timeout = timeout

    def _request(
        self,
        method: str,
        endpoint: str,
        json: Optional[dict] = None,
        timeout: Optional[int] = None,
        raise_for_status: bool = True,
    ) -> requests.Response:
        """Make an API request.

        Args:
            method: HTTP method (GET, POST, PUT, DELETE, PATCH)
            endpoint: API endpoint (e.g., /albums)
            json: JSON body for POST/PUT/PATCH requests
            timeout: Request timeout in seconds (uses default if None)
            raise_for_status: If True, raise exception on non-2xx status

        Returns:
            Response object

        Raises:
            ImmichAPIError: On request failure if raise_for_status is True
        """
        url = f"{self.url}{endpoint}"
        timeout = timeout or self.timeout

        try:
            response = requests.request(
                method,
                url,
                headers=self.headers,
                json=json,
                timeout=timeout,
            )
            if raise_for_status and not response.ok:
                raise ImmichAPIError(
                    f"{method} {endpoint} failed: {response.status_code} {response.text}",
                    status_code=response.status_code,
                )
            return response
        except requests.ConnectionError as e:
            raise ImmichAPIError(f"Connection error: {e}") from e
        except requests.Timeout as e:
            raise ImmichAPIError(f"Request timeout: {e}") from e
        except requests.RequestException as e:
            raise ImmichAPIError(f"Request error: {e}") from e

    # -------------------------------------------------------------------------
    # Connection / Auth
    # -------------------------------------------------------------------------

    def verify_connection(self) -> tuple[bool, Optional[str]]:
        """Verify connection to Immich server.

        Returns:
            Tuple of (success, error_message)
        """
        try:
            response = self._request(
                "GET", "/server/version", raise_for_status=False
            )
            if response.status_code == 200:
                return True, None
            elif response.status_code == 401:
                return False, "Authentication failed - check your API key"
            else:
                return False, f"Server returned status {response.status_code}"
        except ImmichAPIError as e:
            return False, str(e)

    def _request_json(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        """Make a request and return its JSON. Anything else is an ImmichAPIError."""
        response = self._request(method, endpoint, **kwargs)
        try:
            return response.json()
        except ValueError as e:
            raise ImmichAPIError(f"{method} {endpoint} returned no JSON") from e

    def get_user_id(self) -> str:
        """Return the ID of the account that the key belongs to."""
        user = self._request_json("GET", "/users/me")
        if not isinstance(user, dict) or not user.get("id"):
            raise ImmichAPIError("GET /users/me returned no ID")
        return str(user["id"])

    def get_media_extensions(self) -> List[str]:
        """Return the file extensions that Immich accepts as photos and videos."""
        types = self._request_json("GET", "/server/media-types")
        try:
            return [str(e).lower() for e in (*types["image"], *types["video"])]
        except (KeyError, TypeError) as e:
            raise ImmichAPIError("GET /server/media-types is incomplete") from e

    # -------------------------------------------------------------------------
    # Assets
    # -------------------------------------------------------------------------

    def find_by_checksum(self, checksums: Sequence[str]) -> Dict[str, ExistingAsset]:
        """Find the assets of this account that are the same file. Changes nothing.

        Args:
            checksums: SHA-1 of files, in base64.

        Returns:
            Assets by checksum, also hidden ones and those in the trash. A missing
            checksum means that Immich said it doesn't have the file.

        Raises:
            ImmichAPIError: If Immich didn't answer for every file.
        """
        found: Dict[str, ExistingAsset] = {}
        unique = list(dict.fromkeys(checksums))
        for start in range(0, len(unique), CHECK_BATCH_SIZE):
            batch = unique[start : start + CHECK_BATCH_SIZE]
            answer = self._request_json(
                "POST",
                "/assets/bulk-upload-check",
                json={"assets": [{"id": c, "checksum": c} for c in batch]},
                timeout=max(self.timeout, 120),
            )
            try:
                results = {r["id"]: r for r in answer["results"]}
                for checksum in batch:
                    result = results[checksum]
                    if result["action"] == "accept":
                        continue
                    if result.get("reason") != "duplicate" or not result.get("assetId"):
                        raise KeyError("assetId")
                    trashed = result.get("isTrashed")
                    if trashed is None:  # Before Immich 1.115
                        trashed = self.get_asset(result["assetId"])["isTrashed"]
                    found[checksum] = ExistingAsset(result["assetId"], bool(trashed))
            except (KeyError, TypeError) as e:
                raise ImmichAPIError("bulk-upload-check gave no clear answer") from e
        return found

    def get_asset(self, asset_id: str) -> Dict[str, Any]:
        """Return the details of an asset.

        Raises:
            ImmichAPIError: Also if the asset doesn't exist.
        """
        return self._request_json("GET", f"/assets/{asset_id}")

    def set_description(self, asset_id: str, description: str) -> None:
        """Replace the description of an asset. Its file stays the same."""
        self._request("PUT", f"/assets/{asset_id}", json={"description": description})

    def update_asset(self, asset_id: str, changes: Dict[str, Any]) -> None:
        """Change details of an asset, such as its description."""
        self._request("PUT", f"/assets/{asset_id}", json=changes)

    def has_trash(self) -> bool:
        """Whether deleted assets go to a trash. If not, they would be gone at once."""
        features = self._request_json("GET", "/server/features")
        return isinstance(features, dict) and features.get("trash") is True

    def trash_assets(self, asset_ids: Sequence[str]) -> None:
        """Move assets to the trash. Check has_trash() first."""
        self._request(
            "DELETE",
            "/assets",
            json={"ids": list(asset_ids), "force": False},
            timeout=max(self.timeout, 120),
        )

    # -------------------------------------------------------------------------
    # Tags
    # -------------------------------------------------------------------------

    def list_tags(self) -> List[Dict[str, Any]]:
        """Get all tags.

        Returns:
            List of tag objects with id, name/value, color, etc.
        """
        response = self._request("GET", "/tags")
        return response.json()

    def create_tag(self, name: str, color: Optional[str] = None) -> Dict[str, Any]:
        """Create a new tag.

        Args:
            name: Tag name (can include / for hierarchy, e.g., "Platform/Discord")
            color: Optional hex color (e.g., "#4285F4")

        Returns:
            Created tag object with id, name, color, etc.
        """
        body: Dict[str, Any] = {"name": name}
        if color:
            body["color"] = color
        response = self._request("POST", "/tags", json=body)
        return response.json()

    def get_tag(self, tag_id: str) -> Optional[Dict[str, Any]]:
        """Get a tag by ID.

        Args:
            tag_id: Tag UUID

        Returns:
            Tag object or None if not found
        """
        response = self._request(
            "GET", f"/tags/{tag_id}", raise_for_status=False
        )
        if response.status_code == 200:
            return response.json()
        return None

    def find_tag_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        """Find a tag by its exact name.

        Handles API version differences where tag name may be in
        'name' or 'value' field.

        Args:
            name: Tag name to search for (exact match)

        Returns:
            Tag object if found, None otherwise
        """
        tags = self.list_tags()
        for tag in tags:
            # Check both 'name' and 'value' fields depending on API version
            tag_name = tag.get("name") or tag.get("value", "")
            if tag_name == name:
                return tag
        return None

    def update_tag(self, tag_id: str, color: str) -> Optional[Dict[str, Any]]:
        """Update a tag's color.

        Tries PUT first, then PATCH as fallback (API version compatibility).

        Args:
            tag_id: Tag UUID
            color: New hex color (e.g., "#4285F4")

        Returns:
            Updated tag object, or None if update not supported
        """
        body = {"color": color}

        # Try PUT first (some API versions)
        response = self._request(
            "PUT", f"/tags/{tag_id}", json=body, raise_for_status=False
        )
        if response.status_code == 404:
            # Try PATCH as fallback
            response = self._request(
                "PATCH", f"/tags/{tag_id}", json=body, raise_for_status=False
            )

        if response.status_code == 404:
            # Update not supported
            return None

        if not response.ok:
            raise ImmichAPIError(
                f"Failed to update tag: {response.status_code} {response.text}",
                status_code=response.status_code,
            )
        return response.json()

    def delete_tag(self, tag_id: str) -> bool:
        """Delete a tag.

        Args:
            tag_id: Tag UUID

        Returns:
            True if deleted successfully
        """
        response = self._request(
            "DELETE", f"/tags/{tag_id}", raise_for_status=False
        )
        return response.status_code in (200, 204)

    def tag_assets(self, tag_id: str, asset_ids: List[str]) -> List[Dict[str, Any]]:
        """Add assets to a tag (bulk tagging).

        Args:
            tag_id: Tag UUID
            asset_ids: List of asset UUIDs to tag

        Returns:
            Response data (list of results per asset)
        """
        results: List[Dict[str, Any]] = []
        for start in range(0, len(asset_ids), TAG_BATCH_SIZE):
            response = self._request(
                "PUT",
                f"/tags/{tag_id}/assets",
                json={"ids": asset_ids[start : start + TAG_BATCH_SIZE]},
                timeout=max(self.timeout, 120),
            )
            results.extend(response.json())
        return results

    def upsert_tags(
        self, asset_ids: List[str], tag_ids: List[str]
    ) -> Optional[Dict[str, Any]]:
        """Bulk tag multiple assets with multiple tags.

        This endpoint allows tagging many assets with many tags in one call.
        May not exist in all Immich versions.

        Args:
            asset_ids: List of asset UUIDs
            tag_ids: List of tag UUIDs

        Returns:
            Response data, or None if endpoint not available
        """
        if not asset_ids or not tag_ids:
            return None
        response = self._request(
            "PUT",
            "/tags/assets",
            json={"assetIds": asset_ids, "tagIds": tag_ids},
            raise_for_status=False,
        )
        if response.status_code == 404:
            # Endpoint not available in this version
            return None
        if not response.ok:
            raise ImmichAPIError(
                f"Bulk tag failed: {response.status_code} {response.text}",
                status_code=response.status_code,
            )
        return response.json()

    def ensure_platform_tags(
        self,
        platform_colors: Optional[Dict[str, str]] = None,
    ) -> Dict[str, str]:
        """Ensure platform tags exist with correct colors.

        Creates missing tags and updates colors if they differ.
        Matches behavior of standalone/test_immich_api.py setup_platform_tags().

        Args:
            platform_colors: Dict mapping platform name to hex color.
                Defaults to DEFAULT_PLATFORM_COLORS.

        Returns:
            Dict mapping platform name to tag ID
        """
        if platform_colors is None:
            platform_colors = DEFAULT_PLATFORM_COLORS

        platform_to_tag_id: Dict[str, str] = {}

        for platform, color in platform_colors.items():
            existing = self.find_tag_by_name(platform)

            if existing:
                tag_id = existing["id"]
                existing_color = (existing.get("color") or "").upper()
                if existing_color != color.upper():
                    # Try to update color
                    updated = self.update_tag(tag_id, color)
                    if updated:
                        logger.debug("Updated %s tag color to %s", platform, color)
                    else:
                        # Update not supported - delete and recreate
                        self.delete_tag(tag_id)
                        new_tag = self.create_tag(platform, color)
                        tag_id = new_tag["id"]
                        logger.debug("Recreated %s tag with color %s", platform, color)
                else:
                    logger.debug("%s tag already exists with correct color", platform)
                platform_to_tag_id[platform] = tag_id
            else:
                # Create new tag
                tag = self.create_tag(platform, color)
                platform_to_tag_id[platform] = tag["id"]
                logger.debug("Created %s tag with color %s", platform, color)

        return platform_to_tag_id

    # -------------------------------------------------------------------------
    # Albums
    # -------------------------------------------------------------------------

    def list_albums(self) -> List[Dict[str, Any]]:
        """Get all albums.

        Returns:
            List of album objects with id, albumName, etc.
        """
        response = self._request("GET", "/albums")
        return response.json()

    def find_album_by_name(self, album_name: str) -> Optional[Dict[str, Any]]:
        """Find an album by its exact name.

        Args:
            album_name: Album name to search for (exact match)

        Returns:
            Album object if found (basic info only), None otherwise
        """
        albums = self.list_albums()
        for album in albums:
            if album.get("albumName") == album_name:
                return album
        return None

    def add_to_album(self, album_name: str, asset_ids: Sequence[str]) -> None:
        """Add assets to an album, which is created if it doesn't exist.

        Raises:
            ImmichAPIError: If an asset could not be added.
        """
        if not asset_ids:
            return
        album = self.find_album_by_name(album_name)
        if album is None:
            album = self._request_json("POST", "/albums", json={"albumName": album_name})
        self.add_to_album_id(album["id"], asset_ids)

    def find_albums_of(self, asset_id: str) -> List[str]:
        """Return the IDs of the albums that an asset is in."""
        albums = self._request_json("GET", f"/albums?assetId={asset_id}")
        try:
            return [album["id"] for album in albums]
        except (KeyError, TypeError) as e:
            raise ImmichAPIError("GET /albums is incomplete") from e

    def add_to_album_id(self, album_id: str, asset_ids: Sequence[str]) -> None:
        """Add assets to an album.

        Raises:
            ImmichAPIError: If an asset could not be added.
        """
        failed = 0
        for start in range(0, len(asset_ids), CHECK_BATCH_SIZE):
            results = self._request_json(
                "PUT",
                f"/albums/{album_id}/assets",
                json={"ids": list(asset_ids[start : start + CHECK_BATCH_SIZE])},
                timeout=max(self.timeout, 120),
            )
            failed += sum(
                not r.get("success") and r.get("error") != "duplicate" for r in results
            )
        if failed:
            raise ImmichAPIError(f"{failed} asset(s) could not be added to the album")

    def get_album_asset_ids(self, album_name: str) -> Set[str]:
        """Return the IDs of what is in the albums with a name.

        This includes the hidden videos of the Live Photos there. No album is the same
        as an empty one.

        Raises:
            ImmichAPIError: If Immich didn't list everything.
        """
        found: Set[str] = set()
        try:
            for album in self._request_json("GET", "/albums"):
                if album["albumName"] != album_name:
                    continue
                details = self._request_json("GET", f"/albums/{album['id']}")
                # Newer versions leave the assets out
                assets = details.get("assets")
                if assets is None or (not assets and details.get("assetCount")):
                    assets = self._search_album_assets(album["id"])
                for asset in assets:
                    found.add(asset["id"])
                    if asset.get("livePhotoVideoId"):
                        found.add(asset["livePhotoVideoId"])
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            raise ImmichAPIError("The album could not be listed completely") from e
        return found

    def get_album(self, album_id: str) -> Optional[Dict[str, Any]]:
        """Get album details including assets.

        Args:
            album_id: Album UUID

        Returns:
            Album object with assets list, or None if not found
        """
        response = self._request(
            "GET", f"/albums/{album_id}", raise_for_status=False
        )
        if response.status_code == 200:
            return response.json()
        return None

    def get_album_assets(self, album_name: str) -> List[Dict[str, Any]]:
        """Get assets in an album by album name.

        Convenience method that finds album and returns its assets.

        Args:
            album_name: Album name (e.g., "Google/username/photos")

        Returns:
            List of asset objects, empty if album not found
        """
        album = self.find_album_by_name(album_name)
        if not album:
            logger.warning("Album not found: %s", album_name)
            return []

        album_detail = self.get_album(album["id"])
        if not album_detail:
            return []

        if "assets" in album_detail:
            return album_detail["assets"]

        # Newer Immich versions leave the assets out of the album details
        return self._search_album_assets(album["id"])

    def list_assets_with_details(self, album_id: str) -> List[Dict[str, Any]]:
        """List the assets in an album, with their descriptions in exifInfo."""
        return self._search_album_assets(album_id)

    def _search_album_assets(self, album_id: str) -> List[Dict[str, Any]]:
        """List all assets in an album through the paged metadata search."""
        assets: List[Dict[str, Any]] = []
        page = 1
        while True:
            response = self._request(
                "POST",
                "/search/metadata",
                json={
                    "albumIds": [album_id],
                    "page": page,
                    "size": SEARCH_PAGE_SIZE,
                    "withExif": True,
                },
            )
            result = response.json()["assets"]
            assets.extend(result["items"])
            if not result["items"] or not result.get("nextPage"):
                return assets
            page = int(result["nextPage"])

    # -------------------------------------------------------------------------
    # Asset Search (fallback)
    # -------------------------------------------------------------------------

    def search_assets(
        self, page: int = 1, size: int = 100
    ) -> Dict[str, Any]:
        """Search assets via metadata endpoint.

        Fallback method if album details don't include assets.

        Args:
            page: Page number (1-indexed)
            size: Page size

        Returns:
            Search results with 'assets' or 'items' key
        """
        response = self._request(
            "POST",
            "/search/metadata",
            json={"page": page, "size": size},
        )
        return response.json()

