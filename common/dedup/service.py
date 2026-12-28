#!/usr/bin/env python3
"""
Deduplication Service for Cross-Processor Media Deduplication

Orchestrates the analysis of file catalogs to identify duplicates,
select best quality versions, determine primary sources, and merge
metadata across different export sources.
"""

import json
import logging
import math
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from uuid import uuid4

from common.config.runtime import parse_bool_env
from common.dedup.config import DedupConfig, get_dedup_config
from common.dedup.description import (
    SourceEntry,
    build_image_description,
    create_source_entry,
    get_platform_service,
)
from common.dedup.database import HashDatabase, HashDatabaseProtocol
from common.dedup.hashing import (
    compute_content_hash,
    hash_similarity,
    is_fuzzy_matchable,
)
from common.dedup.live_photos import (
    LivePhotoIndex,
    find_split_pairs,
    preferred_candidates,
)
from common.output.progress import PHASE_DEDUP, progress_bar
from common.metadata.schema import get_entry_timestamp

logger = logging.getLogger(__name__)


def _compare_hash_chunk(
    args: Tuple[List[Tuple[int, int, int, int]], float, int],
) -> List[Tuple[int, int, float]]:
    """Compare a chunk of hash pairs for similarity (multiprocessing worker).

    This function is designed to be called by ProcessPoolExecutor for parallel
    perceptual hash comparison. It processes a batch of pre-converted integer
    hash pairs and returns only those that meet the similarity threshold.

    Args:
        args: Tuple of (chunk, threshold, total_bits) where:
            - chunk: List of (index_i, index_j, int_hash_i, int_hash_j) tuples
            - threshold: Minimum similarity to be considered a match
            - total_bits: Number of bits in the hash (256 for 64-char hex)

    Returns:
        List of (index_i, index_j, similarity) tuples for matches above threshold.
    """
    chunk, threshold, total_bits = args
    matches = []

    for i, j, int1, int2 in chunk:
        # Inline bit counting for performance (avoids function call overhead)
        distance = (int1 ^ int2).bit_count()
        similarity = 1.0 - (distance / total_bits)
        if similarity >= threshold:
            matches.append((i, j, similarity))

    return matches


class DeduplicationService:
    """Service for analyzing and deduplicating files across processors.

    Orchestrates the deduplication analysis phase:
    1. Groups files by exact content hash
    2. Groups remaining files by perceptual hash similarity
    3. Validates candidate duplicates using metadata
    4. Selects best quality file for each group
    5. Determines primary source based on timestamp
    6. Merges metadata from all sources

    Attributes:
        db: HashDatabaseProtocol for persistence.
        config: DedupConfig with thresholds and settings.
    """

    def __init__(
        self,
        db: Optional[HashDatabaseProtocol] = None,
        config: Optional[DedupConfig] = None,
    ):
        """Initialize the deduplication service.

        Args:
            db: Optional HashDatabaseProtocol instance. Creates new one if not provided.
            config: Optional DedupConfig. Uses environment config if not provided.
        """
        self.config = config or get_dedup_config()
        self.db: HashDatabaseProtocol = db or HashDatabase(self.config.database_path)
        self._reset_validation_stats()

    def _reset_validation_stats(self) -> None:
        """Reset counters for validation rejections."""
        self._validation_stats: Dict[str, int] = {
            "gps_rejects": 0,
            "aspect_rejects": 0,
        }

    def _log_validation_stats(self) -> None:
        """Log aggregated validation rejection stats."""
        gps = self._validation_stats.get("gps_rejects", 0)
        aspect = self._validation_stats.get("aspect_rejects", 0)
        if gps or aspect:
            logger.info("Dedup validation rejects: gps=%d aspect=%d", gps, aspect)

    def analyze_from_db(self, run_id: str) -> Dict[str, Any]:
        """Analyze catalog entries from database to identify duplicates.

        Reads entries from the database instead of in-memory catalogs,
        enabling memory-efficient deduplication for large export sets.
        Catalog entries should be written to the database via streaming
        before calling this method.

        Args:
            run_id: Processing run identifier used when writing catalog entries.

        Returns:
            Deduplication manifest with structure:
            {
                "version": "1.0",
                "created": ISO timestamp,
                "statistics": {...},
                "duplicates": {
                    content_hash: {
                        "primary": {...},
                        "best_quality": {...},
                        "secondary": [...],
                        "merged_metadata": {...}
                    }
                },
                "live_photo_videos": {...},
                "live_photo_keep": {source_path: partner_source_path}
            }
        """
        # Get run statistics
        self._reset_validation_stats()
        stats = self.db.get_run_statistics(run_id)
        total_files = stats.get("total_files", 0)

        logger.info(f"Analyzing {total_files} files from database (run: {run_id})")

        # Get duplicate content hashes using SQL GROUP BY
        duplicate_hashes = self.db.get_duplicate_content_hashes(run_id)
        logger.info(f"Exact hash groups with duplicates: {len(duplicate_hashes)}")

        # Build exact groups by fetching entries for each duplicate hash
        exact_groups: Dict[str, List[Dict[str, Any]]] = {}
        for content_hash in progress_bar(
            duplicate_hashes, PHASE_DEDUP, "Loading duplicate groups"
        ):
            entries = self.db.get_entries_by_hash(run_id, content_hash)
            if len(entries) > 1:
                exact_groups[content_hash] = entries

        # Register files in the persistent database for future lookups
        # (iterate in batches to avoid loading all files at once)
        live_photo_index = LivePhotoIndex()
        for entry in progress_bar(
            self.db.iter_all_entries(run_id, batch_size=1000),
            PHASE_DEDUP,
            "Registering files",
            total=total_files,
        ):
            live_photo_index.add(entry)
            self.db.register(
                content_hash=entry.get("content_hash", ""),
                processor=entry.get("_processor", "Unknown"),
                source_path=entry.get("source_path", ""),
                perceptual_hash=entry.get("perceptual_hash"),
                file_size=entry.get("file_size"),
                dimensions=entry.get("dimensions"),
                metadata=entry.get("metadata"),
            )

        # Group remaining by perceptual hash (if enabled)
        perceptual_groups: Dict[str, List[Dict[str, Any]]] = {}
        if self.config.use_perceptual:
            # Get files not in exact groups that have perceptual hashes
            grouped_hashes = set(exact_groups.keys())
            ungrouped = list(
                progress_bar(
                    self.db.iter_entries_with_perceptual_hash(
                        run_id, exclude_hashes=grouped_hashes, batch_size=1000
                    ),
                    PHASE_DEDUP,
                    "Loading perceptual hashes",
                )
            )
            # Add representatives from exact groups for cross-group perceptual matching
            representatives = self._get_exact_group_representatives(exact_groups)
            # Filter representatives to only those with perceptual hashes
            representatives = [r for r in representatives if r.get("perceptual_hash")]
            # Hashes cached by earlier versions may include videos; never match those
            ungrouped = [
                f for f in ungrouped if is_fuzzy_matchable(f.get("source_path", ""))
            ]
            representatives = [
                r
                for r in representatives
                if is_fuzzy_matchable(r.get("source_path", ""))
            ]
            perceptual_candidates = ungrouped + representatives
            logger.info(
                f"Perceptual candidates: {len(ungrouped)} ungrouped + "
                f"{len(representatives)} exact group reps"
            )
            if perceptual_candidates:
                perceptual_groups = self._group_by_perceptual_hash(
                    perceptual_candidates
                )
                # Expand perceptual groups to include full exact groups
                perceptual_groups = self._expand_perceptual_groups(
                    perceptual_groups, exact_groups
                )
                logger.info(
                    f"Perceptual hash groups with duplicates: {len(perceptual_groups)}"
                )

        # Build manifest - we need all_files count for statistics
        # But we don't need all files in memory, just the groups
        manifest = self._build_manifest_from_groups(
            total_files=total_files,
            exact_groups=exact_groups,
            perceptual_groups=perceptual_groups,
            live_photo_partners=live_photo_index.partners(),
        )

        # Add Live Photo video mapping for atomic pair deduplication
        # Stream through entries to build the map without loading all into memory
        video_map = {}
        for entry in self.db.iter_all_entries(run_id, batch_size=1000):
            video_path = entry.get("live_photo_video")
            if video_path and entry.get("content_hash"):
                video_map[video_path] = entry["content_hash"]
        manifest["live_photo_videos"] = video_map

        self._log_validation_stats()
        return manifest

    def _build_manifest_from_groups(
        self,
        total_files: int,
        exact_groups: Dict[str, List[Dict[str, Any]]],
        perceptual_groups: Dict[str, List[Dict[str, Any]]],
        live_photo_partners: Optional[Dict[str, Set[str]]] = None,
    ) -> Dict[str, Any]:
        """Build manifest from pre-computed groups.

        Constructs the deduplication manifest from exact and perceptual
        hash groups, computing statistics and organizing duplicate entries.

        Args:
            total_files: Total number of files in the run.
            exact_groups: Groups from exact hash matching.
            perceptual_groups: Groups from perceptual hash matching.
            live_photo_partners: Source path -> partner paths for Live Photos.

        Returns:
            Complete manifest dictionary.
        """
        duplicates = {}
        total_duplicates = 0
        space_saved = 0
        partners = live_photo_partners or {}
        preferred = preferred_candidates(exact_groups, partners)
        dropped: Dict[str, int] = {}  # source_path -> file_size

        # Process exact hash groups
        for content_hash, files in progress_bar(
            exact_groups.items(),
            PHASE_DEDUP,
            "Building manifest (exact)",
            total=len(exact_groups),
        ):
            entry, count, saved = self._build_duplicate_entry(
                files, "exact", content_hash, preferred.get(content_hash)
            )
            duplicates[content_hash] = entry
            for f in files:
                if f.get("source_path") != entry["best_quality"]["source_path"]:
                    dropped[f.get("source_path", "")] = f.get("file_size") or 0
            total_duplicates += count
            space_saved += saved

        # Process perceptual hash groups
        for group_id, files in progress_bar(
            perceptual_groups.items(),
            PHASE_DEDUP,
            "Building manifest (perceptual)",
            total=len(perceptual_groups),
        ):
            entry, count, saved = self._build_duplicate_entry(files, "perceptual")
            # Use best file's content hash as key, with UUID fallback to prevent collision
            best = self._select_best_file(files)
            content_hash = best.get("content_hash")
            key = f"perceptual_{content_hash or f'{group_id}_{uuid4().hex[:8]}'}"
            duplicates[key] = entry
            for f in files:
                # Exact groups take precedence in is_file_primary_by_hash()
                if (
                    f.get("content_hash") not in exact_groups
                    and f.get("source_path") != entry["best_quality"]["source_path"]
                ):
                    dropped[f.get("source_path", "")] = f.get("file_size") or 0
            total_duplicates += count
            space_saved += saved

        # Keep both halves of a Live Photo if either one is kept
        live_photo_keep = find_split_pairs(dropped, partners)
        if live_photo_keep:
            total_duplicates -= len(live_photo_keep)
            space_saved -= sum(dropped[path] for path in live_photo_keep)
            logger.info(
                "Keeping %d duplicate file(s) so Live Photos stay complete",
                len(live_photo_keep),
            )

        # Build statistics
        unique_files = total_files - total_duplicates

        manifest = {
            "version": "1.0",
            "created": datetime.now(timezone.utc).isoformat(),
            "statistics": {
                "total_files_scanned": total_files,
                "unique_files": unique_files,
                "duplicate_groups": len(duplicates),
                "duplicates_found": total_duplicates,
                "space_saved_bytes": space_saved,
            },
            "duplicates": duplicates,
            "live_photo_keep": live_photo_keep,
        }

        logger.info(
            f"Manifest built: {unique_files} unique, "
            f"{total_duplicates} duplicates, "
            f"{space_saved / (1024 * 1024):.1f} MB saved"
        )

        return manifest

    def _build_duplicate_entry(
        self,
        files: List[Dict[str, Any]],
        match_type: str,
        content_hash: Optional[str] = None,
        preferred: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[Dict[str, Any], int, int]:
        """Build a single duplicate entry with statistics.

        Constructs a duplicate entry dictionary for either exact or perceptual
        matches, along with the count of duplicates and space saved.

        Args:
            files: List of file entries in the duplicate group.
            match_type: Either "exact" or "perceptual".
            content_hash: For exact matches, the shared content hash.
                          For perceptual matches, None (uses individual hashes).
            preferred: Members to pick the kept file from (default: all files).

        Returns:
            Tuple of (entry_dict, duplicate_count, space_saved_bytes).
        """
        best = self._select_best_file(preferred or files)
        primary = self._determine_primary_source(files)
        merged = self._merge_metadata(files)

        # For exact matches, use the shared content_hash
        # For perceptual matches, use individual file hashes
        primary_hash = content_hash if content_hash else primary.get("content_hash")
        best_hash = content_hash if content_hash else best.get("content_hash")

        # Exclude best_quality from secondary list since that's the file being kept.
        # Note: We filter by best (not primary) because best_quality determines
        # which file is outputted, while primary is only used for timestamp attribution.
        secondary_files = [
            f for f in files if f.get("source_path") != best.get("source_path")
        ]

        entry = {
            "match_type": match_type,
            "primary": {
                "processor": primary.get("_processor"),
                "source_path": primary.get("source_path"),
                "content_hash": primary_hash,
                "file_size": primary.get("file_size"),
                "context": primary.get("metadata", {}),
            },
            "best_quality": {
                "processor": best.get("_processor"),
                "source_path": best.get("source_path"),
                "content_hash": best_hash,
                "file_size": best.get("file_size"),
            },
            "secondary": [
                {
                    "processor": f.get("_processor"),
                    "source_path": f.get("source_path"),
                    "content_hash": f.get("content_hash"),
                    "context": f.get("metadata", {}),
                }
                for f in secondary_files
            ],
            "merged_metadata": merged,
        }

        duplicate_count = len(secondary_files)

        if match_type == "exact":
            # For exact duplicates, all files are identical, so use best file size
            file_size = best.get("file_size", 0)
            space_saved = file_size * duplicate_count
        else:
            # For perceptual duplicates, sum actual secondary file sizes
            space_saved = sum(f.get("file_size", 0) for f in secondary_files)

        return entry, duplicate_count, space_saved

    def _group_by_perceptual_hash(
        self,
        files: List[Dict[str, Any]],
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Group files by perceptual hash similarity.

        Uses clustering to find groups of similar images. When PARALLEL_DEDUP
        is enabled (default), comparison is parallelized across multiple processes.

        Args:
            files: List of file entries without exact hash matches.

        Returns:
            Dict mapping group ID to list of similar file entries.
        """
        if not files:
            return {}

        threshold = self.config.perceptual_threshold

        # Build list of files with perceptual hashes
        hashable = [f for f in files if f.get("perceptual_hash")]

        if not hashable:
            return {}

        use_parallel = parse_bool_env(os.environ.get("PARALLEL_DEDUP"), default=True)
        num_pairs = len(hashable) * (len(hashable) - 1) // 2

        # Use parallel comparison for large datasets
        if use_parallel and num_pairs > 1000:
            return self._group_by_perceptual_hash_parallel(hashable, threshold)
        else:
            return self._group_by_perceptual_hash_sequential(hashable, threshold)

    def _group_by_perceptual_hash_sequential(
        self,
        hashable: List[Dict[str, Any]],
        threshold: float,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Sequential perceptual hash grouping (original implementation).

        Args:
            hashable: List of file entries with perceptual hashes.
            threshold: Minimum similarity threshold.

        Returns:
            Dict mapping group ID to list of similar file entries.
        """
        groups = {}
        group_id = 0
        assigned = set()

        # Precompute GPS tuples and aspect ratios once per file
        # (avoids repeated dict lookups and divisions in _validate_duplicate_pair)
        for f in hashable:
            metadata = f.get("metadata", {})
            gps = metadata.get("gps", {})
            lat, lon = gps.get("latitude", 0), gps.get("longitude", 0)
            f["_gps"] = (lat, lon) if (lat != 0 or lon != 0) else None

            dims = f.get("dimensions")
            if dims and len(dims) == 2 and dims[1] > 0:
                f["_aspect_ratio"] = dims[0] / dims[1]
            else:
                f["_aspect_ratio"] = None

        for i, file1 in progress_bar(
            list(enumerate(hashable)),
            PHASE_DEDUP,
            "Comparing perceptual hashes",
        ):
            if i in assigned:
                continue

            hash1 = file1.get("perceptual_hash")
            if not hash1:
                continue

            # Find all similar files
            similar = [file1]
            assigned.add(i)

            for j, file2 in enumerate(hashable[i + 1 :], start=i + 1):
                if j in assigned:
                    continue

                hash2 = file2.get("perceptual_hash")
                if not hash2:
                    continue

                try:
                    similarity = hash_similarity(hash1, hash2)
                    if similarity >= threshold:
                        # Validate with metadata
                        if self._validate_duplicate_pair(file1, file2):
                            similar.append(file2)
                            assigned.add(j)
                except (ValueError, TypeError):
                    continue

            # Only keep groups with duplicates
            if len(similar) > 1:
                groups[f"perceptual_{group_id}"] = similar
                group_id += 1

        return groups

    def _group_by_perceptual_hash_parallel(
        self,
        hashable: List[Dict[str, Any]],
        threshold: float,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Parallel perceptual hash grouping using ProcessPoolExecutor.

        Distributes hash comparisons across multiple processes for better
        CPU utilization on large datasets.

        Memory-efficient implementation: generates pairs in streaming chunks
        rather than building all pairs upfront. This keeps memory usage bounded
        regardless of dataset size.

        Args:
            hashable: List of file entries with perceptual hashes.
            threshold: Minimum similarity threshold.

        Returns:
            Dict mapping group ID to list of similar file entries.
        """
        import multiprocessing

        num_files = len(hashable)
        num_pairs = num_files * (num_files - 1) // 2

        logger.info(
            f"Parallel perceptual hash comparison: {num_files} files, "
            f"{num_pairs:,} pairs"
        )

        # Extract hashes once for efficient access
        hashes = [f.get("perceptual_hash") for f in hashable]

        # Precompute hash integers once (avoids repeated int(h, 16) in workers)
        hash_ints = [int(h, 16) if h else None for h in hashes]

        # Compute total bits from first valid hash (256 for 64-char hex = 16x16 dhash)
        total_bits = 256
        for h in hashes:
            if h:
                total_bits = len(h) * 4
                break

        # Precompute GPS tuples and aspect ratios once per file
        # (avoids repeated dict lookups and divisions in _validate_duplicate_pair)
        for f in hashable:
            metadata = f.get("metadata", {})
            gps = metadata.get("gps", {})
            lat, lon = gps.get("latitude", 0), gps.get("longitude", 0)
            f["_gps"] = (lat, lon) if (lat != 0 or lon != 0) else None

            dims = f.get("dimensions")
            if dims and len(dims) == 2 and dims[1] > 0:
                f["_aspect_ratio"] = dims[0] / dims[1]
            else:
                f["_aspect_ratio"] = None

        # Determine chunking parameters
        num_workers = min(multiprocessing.cpu_count(), 12)
        # Use smaller chunks to keep memory bounded (each chunk ~50K pairs max)
        chunk_size = 50000
        total_chunks = (num_pairs + chunk_size - 1) // chunk_size

        logger.info(
            f"Processing ~{total_chunks:,} chunks with {num_workers} workers "
            f"(streaming, memory-efficient)"
        )

        # Union-Find structure for clustering (memory: O(n) where n=num_files)
        parent = list(range(num_files))
        rank = [0] * num_files  # For union by rank optimization

        def find(x: int) -> int:
            # Path compression
            if parent[x] != x:
                parent[x] = find(parent[x])
            return parent[x]

        def union(x: int, y: int) -> None:
            # Union by rank
            px, py = find(x), find(y)
            if px != py:
                if rank[px] < rank[py]:
                    px, py = py, px
                parent[py] = px
                if rank[px] == rank[py]:
                    rank[px] += 1

        # Process pairs in streaming chunks to avoid memory explosion
        matches_found = 0
        chunks_processed = 0

        with ProcessPoolExecutor(max_workers=num_workers) as executor:
            # Generator that yields chunks of pairs (memory-efficient)
            # Uses precomputed integer hashes to avoid repeated int() conversions
            def generate_pair_chunks():
                chunk = []
                for i in range(num_files):
                    int1 = hash_ints[i]
                    if int1 is None:
                        continue
                    for j in range(i + 1, num_files):
                        int2 = hash_ints[j]
                        if int2 is None:
                            continue
                        chunk.append((i, j, int1, int2))
                        if len(chunk) >= chunk_size:
                            yield chunk
                            chunk = []
                if chunk:
                    yield chunk

            # Submit chunks as they're generated (bounded memory)
            # Use a sliding window of pending futures to limit memory
            max_pending = num_workers * 2
            pending_futures = []
            chunk_generator = generate_pair_chunks()

            def submit_next_chunk():
                try:
                    chunk = next(chunk_generator)
                    future = executor.submit(
                        _compare_hash_chunk, (chunk, threshold, total_bits)
                    )
                    pending_futures.append(future)
                    return True
                except StopIteration:
                    return False

            # Prime the pipeline
            for _ in range(max_pending):
                if not submit_next_chunk():
                    break

            # Process results as they complete
            for _ in progress_bar(
                range(total_chunks),
                PHASE_DEDUP,
                "Comparing perceptual hashes",
            ):
                if not pending_futures:
                    break

                # Wait for the oldest future to complete
                future = pending_futures.pop(0)
                chunk_matches = future.result()
                chunks_processed += 1

                # Process matches immediately (union into groups)
                for i, j, _similarity in chunk_matches:
                    if self._validate_duplicate_pair(hashable[i], hashable[j]):
                        union(i, j)
                        matches_found += 1

                # Submit next chunk to keep pipeline full
                submit_next_chunk()

            # Drain any remaining futures
            for future in pending_futures:
                chunk_matches = future.result()
                chunks_processed += 1
                for i, j, _similarity in chunk_matches:
                    if self._validate_duplicate_pair(hashable[i], hashable[j]):
                        union(i, j)
                        matches_found += 1

        if matches_found == 0:
            logger.info("No perceptual matches found")
            return {}

        logger.info(
            f"Found {matches_found:,} validated matches in {chunks_processed:,} chunks"
        )

        # Build groups from union-find structure
        group_members: Dict[int, List[int]] = defaultdict(list)
        for i in range(num_files):
            root = find(i)
            group_members[root].append(i)

        # Convert to output format, only keeping groups with 2+ members
        groups = {}
        group_id = 0
        for members in group_members.values():
            if len(members) > 1:
                groups[f"perceptual_{group_id}"] = [hashable[i] for i in members]
                group_id += 1

        logger.info(f"Created {len(groups)} perceptual duplicate groups")
        return groups

    def _get_exact_group_representatives(
        self,
        exact_groups: Dict[str, List[Dict[str, Any]]],
    ) -> List[Dict[str, Any]]:
        """Get one representative file from each exact hash group.

        These representatives are included in perceptual matching so that
        ungrouped files can be matched against files that are in exact groups.

        Args:
            exact_groups: Exact hash groups keyed by content hash.

        Returns:
            List of representative files (first file from each group).
        """
        representatives = []
        for files in exact_groups.values():
            if files:
                # Use first file as representative, mark it as a representative
                rep = dict(files[0])
                rep["_exact_group_representative"] = True
                representatives.append(rep)
        return representatives

    def _expand_perceptual_groups(
        self,
        perceptual_groups: Dict[str, List[Dict[str, Any]]],
        exact_groups: Dict[str, List[Dict[str, Any]]],
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Expand perceptual groups to include full exact groups.

        When a perceptual group contains a representative from an exact group,
        replace that representative with all files from the exact group.
        Also removes absorbed exact groups from exact_groups to avoid
        double-counting in the manifest.

        Args:
            perceptual_groups: Groups from perceptual hash matching.
            exact_groups: Original exact hash groups (modified in-place to remove
                absorbed groups).

        Returns:
            Expanded perceptual groups with full exact group contents.
        """
        expanded = {}
        absorbed_exact_hashes = set()

        for group_id, files in perceptual_groups.items():
            expanded_files = []
            for f in files:
                if f.get("_exact_group_representative"):
                    # Replace representative with full exact group
                    content_hash = f.get("content_hash")
                    if content_hash in exact_groups:
                        expanded_files.extend(exact_groups[content_hash])
                        absorbed_exact_hashes.add(content_hash)
                    else:
                        expanded_files.append(f)
                else:
                    expanded_files.append(f)
            expanded[group_id] = expanded_files

        # Remove absorbed exact groups to avoid double-counting in manifest
        for content_hash in absorbed_exact_hashes:
            if content_hash in exact_groups:
                del exact_groups[content_hash]
                # High-cardinality detail omitted; summary logged below.

        if absorbed_exact_hashes:
            logger.info(
                f"Absorbed {len(absorbed_exact_hashes)} exact groups into perceptual groups"
            )

        return expanded

    def _validate_duplicate_pair(
        self,
        file1: Dict[str, Any],
        file2: Dict[str, Any],
    ) -> bool:
        """Validate that two files are likely true duplicates.

        Uses metadata consistency checks: GPS distance, timestamp delta,
        and aspect ratio similarity. Uses precomputed _gps and _aspect_ratio
        fields when available for performance.

        Args:
            file1: First file entry.
            file2: Second file entry.

        Returns:
            True if files pass validation checks.
        """
        # Use precomputed GPS if available, otherwise extract
        gps1 = file1.get("_gps")
        if gps1 is None:
            gps1 = self._extract_gps(file1)
        gps2 = file2.get("_gps")
        if gps2 is None:
            gps2 = self._extract_gps(file2)

        if gps1 and gps2:
            distance = self._haversine_distance(gps1, gps2)
            if distance > self.config.validate_gps_distance:
                self._validation_stats["gps_rejects"] += 1
                return False

        # NOTE: Timestamp validation intentionally removed.
        # Different processors use different timestamp semantics (capture time vs send time).
        # A photo taken in 2018 and sent via messaging in 2024 would have a 6-year delta
        # but is still the same image. The perceptual hash threshold (0.92) and other
        # validations (GPS, aspect ratio) are sufficient to prevent false positives.

        # Use precomputed aspect ratio if available, otherwise compute
        ratio1 = file1.get("_aspect_ratio")
        if ratio1 is None:
            dims1 = file1.get("dimensions")
            if dims1 and len(dims1) == 2 and dims1[1] > 0:
                ratio1 = dims1[0] / dims1[1]

        ratio2 = file2.get("_aspect_ratio")
        if ratio2 is None:
            dims2 = file2.get("dimensions")
            if dims2 and len(dims2) == 2 and dims2[1] > 0:
                ratio2 = dims2[0] / dims2[1]

        if ratio1 and ratio2:
            ratio_diff = abs(ratio1 - ratio2) / max(ratio1, ratio2)
            if ratio_diff > self.config.validate_aspect_ratio:
                self._validation_stats["aspect_rejects"] += 1
                return False

        return True

    def _extract_gps(
        self,
        file_entry: Dict[str, Any],
    ) -> Optional[Tuple[float, float]]:
        """Extract GPS coordinates from file entry.

        Args:
            file_entry: File entry with metadata.

        Returns:
            Tuple of (latitude, longitude) or None.
        """
        metadata = file_entry.get("metadata", {})
        gps = metadata.get("gps", {})

        lat = gps.get("latitude", 0)
        lon = gps.get("longitude", 0)

        if lat != 0 or lon != 0:
            return (lat, lon)

        return None

    def _extract_timestamp(
        self,
        file_entry: Dict[str, Any],
    ) -> Optional[datetime]:
        """Extract timestamp from file entry.

        Args:
            file_entry: File entry with metadata.

        Returns:
            datetime object or None.
        """
        # Try direct timestamp field using centralized helper
        ts = get_entry_timestamp(file_entry)
        if isinstance(ts, datetime):
            return ts
        if isinstance(ts, str):
            try:
                return datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                pass

        # Try nested metadata dict (catalog entries may have metadata subdict)
        metadata = file_entry.get("metadata", {})
        ts = get_entry_timestamp(metadata)
        if isinstance(ts, datetime):
            return ts
        if isinstance(ts, str):
            try:
                return datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                pass

        return None

    @staticmethod
    def _haversine_distance(
        coord1: Tuple[float, float],
        coord2: Tuple[float, float],
    ) -> float:
        """Calculate distance between two GPS coordinates in meters.

        Uses Haversine formula for great-circle distance.

        Args:
            coord1: (latitude, longitude) of first point.
            coord2: (latitude, longitude) of second point.

        Returns:
            Distance in meters.
        """
        R = 6371000  # Earth's radius in meters

        lat1, lon1 = math.radians(coord1[0]), math.radians(coord1[1])
        lat2, lon2 = math.radians(coord2[0]), math.radians(coord2[1])

        dlat = lat2 - lat1
        dlon = lon2 - lon1

        a = (
            math.sin(dlat / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        )
        c = 2 * math.asin(math.sqrt(a))

        return R * c

    def _select_best_file(
        self,
        candidates: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Select the best quality file from candidates.

        Priority: file_size > dimensions > has_exif

        Args:
            candidates: List of file entries.

        Returns:
            Best quality file entry.
        """

        def quality_score(entry: Dict[str, Any]) -> Tuple[int, int, int]:
            file_size = entry.get("file_size", 0)

            dims = entry.get("dimensions")
            if dims and len(dims) == 2:
                pixels = dims[0] * dims[1]
            else:
                pixels = 0

            metadata = entry.get("metadata", {})
            has_exif = 1 if metadata.get("has_exif") else 0

            return (file_size, pixels, has_exif)

        return max(candidates, key=quality_score)

    def _determine_primary_source(
        self,
        candidates: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Determine the primary source based on earliest timestamp.

        Args:
            candidates: List of file entries.

        Returns:
            Primary source file entry.
        """
        entries_with_ts = []

        for entry in candidates:
            ts = self._extract_timestamp(entry)
            if ts:
                entries_with_ts.append((ts, entry))

        if entries_with_ts:
            # Sort by timestamp, prefer timezone-aware
            def sort_key(item: Tuple[datetime, Dict]) -> Tuple[int, datetime]:
                ts, _ = item
                # Prefer timezone-aware (0) over naive (1)
                tz_priority = 0 if ts.tzinfo else 1
                return (tz_priority, ts)

            entries_with_ts.sort(key=sort_key)
            return entries_with_ts[0][1]

        # Fallback to first entry
        return candidates[0]

    def _merge_metadata(
        self,
        candidates: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Merge metadata from all candidate files.

        Merge strategies per field:
        - timestamp: Earliest with timezone preference
        - gps: First non-zero
        - camera_info: Most detailed
        - people: Union
        - albums: All with source attribution

        Args:
            candidates: List of file entries.

        Returns:
            Merged metadata dictionary.
        """
        merged = {
            "timestamp": None,
            "gps": None,
            "camera_info": {},
            "people": [],
            "albums": [],
            "provenance": [],
        }

        # Collect all timestamps
        timestamps = []
        for entry in candidates:
            ts = self._extract_timestamp(entry)
            if ts:
                timestamps.append(ts)

        # Use earliest timestamp, prefer timezone-aware
        if timestamps:
            tz_aware = [ts for ts in timestamps if ts.tzinfo]
            tz_naive = [ts for ts in timestamps if not ts.tzinfo]

            if tz_aware:
                merged["timestamp"] = min(tz_aware).isoformat()
            elif tz_naive:
                merged["timestamp"] = min(tz_naive).isoformat()

        # Collect GPS (first non-zero)
        for entry in candidates:
            gps = self._extract_gps(entry)
            if gps:
                merged["gps"] = {"latitude": gps[0], "longitude": gps[1]}
                break

        # Collect camera info (most detailed)
        best_camera = {}
        for entry in candidates:
            metadata = entry.get("metadata", {})
            camera = metadata.get("camera_info", {})
            if len(camera) > len(best_camera):
                best_camera = camera
        merged["camera_info"] = best_camera

        # Collect people (union)
        people_set = set()
        for entry in candidates:
            metadata = entry.get("metadata", {})
            people = metadata.get("people", [])
            people_set.update(people)
        merged["people"] = sorted(list(people_set))

        # Collect albums with source attribution
        for entry in candidates:
            processor = entry.get("_processor", "Unknown")
            metadata = entry.get("metadata", {})
            albums = metadata.get("albums", [])
            for album in albums:
                merged["albums"].append(
                    {
                        "name": album,
                        "source": processor,
                    }
                )

        # Record provenance from all sources
        for entry in candidates:
            merged["provenance"].append(
                {
                    "processor": entry.get("_processor"),
                    "source_path": entry.get("source_path"),
                }
            )

        return merged


def save_manifest(manifest: Dict[str, Any], output_path: Path) -> None:
    """Save deduplication manifest to JSON file.

    Args:
        manifest: Manifest dictionary.
        output_path: Path to output JSON file.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    logger.info(f"Saved deduplication manifest to {output_path}")


def is_file_primary_by_hash(
    manifest: Dict[str, Any],
    content_hash: str,
    processor_name: str,
    source_path: Optional[str] = None,
) -> bool:
    """Check if a file with given hash should be copied by this processor.

    This function enables hash-based deduplication lookup, which works correctly
    even when files are preprocessed to temporary directories (where path-based
    matching would fail due to path mismatch between catalog and process phases).

    The processor with the BEST QUALITY file is the one that should copy,
    ensuring the highest quality version is always outputted. Primary attribution
    (earliest timestamp) is preserved in merged_metadata for timestamps and
    description provenance.

    When source_path is provided, this function also handles within-processor
    deduplication (e.g., same file in multiple iMessage exports). Without
    source_path, only cross-processor deduplication is checked.

    Args:
        manifest: Deduplication manifest from analyze_from_db().
        content_hash: xxHash64 content hash of the file to check.
        processor_name: Name of the processor checking the file.
        source_path: Optional path to the source file. When provided, enables
            within-processor deduplication by checking if this specific file
            is the best quality copy.

    Returns:
        True if this processor should copy the file (best quality or not in manifest).
        False if another processor/file has the best quality for this file.
    """
    # Kept despite being a duplicate, because its Live Photo partner is kept
    if source_path is not None and source_path in manifest.get("live_photo_keep", {}):
        return True

    duplicates = manifest.get("duplicates", {})

    # For exact hash matches, the content_hash is the dictionary key
    if content_hash in duplicates:
        group = duplicates[content_hash]
        # Use best_quality processor to determine who copies the file
        # This ensures highest quality file is always outputted
        best_quality = group.get("best_quality", {})
        best_processor = best_quality.get("processor")

        # Cross-processor check: different processor has the best quality
        if best_processor != processor_name:
            return False

        # Same processor - check source_path for within-processor dedup
        if source_path is not None:
            best_source = best_quality.get("source_path")
            if best_source and best_source != source_path:
                # Same processor but different source file - this is not best quality
                return False

        return True

    # For perceptual hash groups, we need to search by content_hash in entries
    for key, group in duplicates.items():
        if not key.startswith("perceptual_"):
            continue

        # Use best_quality for perceptual groups too
        best_quality = group.get("best_quality", {})

        # Check if best_quality has this content_hash
        if best_quality.get("content_hash") == content_hash:
            best_processor = best_quality.get("processor")

            # Cross-processor check
            if best_processor != processor_name:
                return False

            # Within-processor check
            if source_path is not None:
                best_source = best_quality.get("source_path")
                if best_source and best_source != source_path:
                    return False

            return True

        # Check if primary has this content_hash (but is not best quality)
        primary = group.get("primary", {})
        if primary.get("content_hash") == content_hash:
            # This file is part of a perceptual group but not the best quality
            return False

        # Check if any secondary has this content_hash
        for secondary in group.get("secondary", []):
            if secondary.get("content_hash") == content_hash:
                # This file is a secondary - not the best quality
                return False

    # Not in manifest = treat as primary (not a duplicate)
    return True


def _is_live_photo_video_primary(
    manifest: Dict[str, Any],
    file_path: Path,
    processor_name: str,
) -> Optional[bool]:
    """Check if a Live Photo video should be processed based on its image's status.

    Args:
        manifest: Deduplication manifest from analyze_from_db().
        file_path: Path to the video file.
        processor_name: Name of the processor checking the file.

    Returns:
        True if the video should be copied (image is primary for this processor).
        False if the video should be skipped (image is secondary).
        None if this is not a Live Photo video in the manifest.
    """
    live_photo_videos = manifest.get("live_photo_videos", {})
    file_path_str = str(file_path)

    # Check if this file path is a known Live Photo video
    if file_path_str in live_photo_videos:
        image_hash = live_photo_videos[file_path_str]
        # Follow the image's dedup decision
        return is_file_primary_by_hash(manifest, image_hash, processor_name)

    return None


def get_live_photo_base_for_hash(
    manifest: Dict[str, Any],
    heic_hash: str,
    filename_prefix: str,
    export_username: str,
) -> Optional[str]:
    """Get the output base filename for a Live Photo HEIC by its content hash.

    Used for cross-export pairing when a Live Photo MOV needs to match its
    paired HEIC, but the HEIC was processed by a different export (skipped
    as secondary in the current export).

    This function looks up the HEIC in the dedup manifest and generates the
    base filename that would have been used when the HEIC was processed,
    allowing the MOV to use the same base with a different extension.

    Args:
        manifest: Deduplication manifest from analyze_from_db().
        heic_hash: Content hash (xxHash64) of the paired HEIC image.
        filename_prefix: Prefix for generated filename (e.g., "imessage").
        export_username: Username/device identifier for filename generation.

    Returns:
        Base filename (without extension) if HEIC found in manifest, None otherwise.
    """
    from common.text.parse import parse_timestamp_flexible

    duplicates = manifest.get("duplicates", {})

    # Look up the HEIC hash in the duplicates
    if heic_hash not in duplicates:
        return None

    group = duplicates[heic_hash]
    best_quality = group.get("best_quality", {})

    # Get the canonical timestamp for this hash
    merged_metadata = group.get("merged_metadata", {})
    timestamp_str = merged_metadata.get("timestamp")

    if not timestamp_str:
        # Try to get timestamp from best_quality context or primary
        primary = group.get("primary", {})
        context = best_quality.get("context", primary.get("context", {}))
        timestamp_str = get_entry_timestamp(context)

    if not timestamp_str:
        return None

    # Parse the canonical timestamp and generate the base filename
    dt = parse_timestamp_flexible(timestamp_str)
    if dt is None:
        return None

    # Generate base filename matching FilenameGenerator format
    # Format: {prefix}-{username}-{YYYYMMDD}
    base = f"{filename_prefix}-{export_username}-{dt.strftime('%Y%m%d')}"
    return base


def filter_primary_files(
    files: List[Path],
    dedup_manifest: Optional[Dict[str, Any]],
    processor_name: str,
) -> Tuple[List[Path], int]:
    """Filter files to only include primary copies based on dedup manifest.

    Convenience function that wraps is_file_primary_by_hash() for batch filtering.
    Computes content hash for each file and checks against the manifest.

    Args:
        files: List of file paths to filter.
        dedup_manifest: Deduplication manifest from analyze_from_db(). If None, all files
            are returned as primary.
        processor_name: Name of the calling processor (e.g., "Google Chat").

    Returns:
        Tuple of (filtered files list, count of skipped secondary files).

    Example:
        >>> primary_files, skipped = filter_primary_files(
        ...     media_files, manifest, "Google Photos"
        ... )
        >>> logger.info(f"Processing {len(primary_files)} files, skipped {skipped}")
    """
    if not dedup_manifest:
        return files, 0

    filtered = []
    for f in progress_bar(files, PHASE_DEDUP, "Filtering duplicates"):
        # First check if this is a Live Photo video component
        live_photo_result = _is_live_photo_video_primary(
            dedup_manifest, f, processor_name
        )
        if live_photo_result is not None:
            # This is a Live Photo video - follow image's decision
            if live_photo_result:
                filtered.append(f)
            continue

        # Standard dedup check for non-Live Photo files
        content_hash = compute_content_hash(f)
        # Pass source_path for within-processor dedup
        if is_file_primary_by_hash(
            dedup_manifest, content_hash, processor_name, str(f)
        ):
            filtered.append(f)

    skipped = len(files) - len(filtered)
    if skipped > 0:
        logger.info(f"Skipped {skipped} secondary files (dedup)")

    return filtered, skipped


def get_merged_description_for_file(
    manifest: Dict[str, Any],
    source_path: str,
) -> Optional[str]:
    """Get merged ImageDescription for a primary file.

    Looks up the file in the manifest and builds a formatted description
    that includes provenance information from all sources (primary and
    secondary) where this file appeared.

    Uses platform/service mapping to convert processor names (e.g., "Google Photos")
    to unified format (e.g., "Google" + "photos"). The description builder handles
    context folding for same-source entries and relative path notation.

    Timestamps are normalized to the canonical merged timestamp (earliest across
    all sources) to ensure consistent display and prevent duplicate entries from
    appearing with different dates due to export quirks.

    Args:
        manifest: Deduplication manifest.
        source_path: Path to check.

    Returns:
        Formatted ImageDescription string if file is primary in a duplicate
        group, None if file is not in manifest or is a secondary file.
    """
    for group in manifest.get("duplicates", {}).values():
        primary = group.get("primary", {})
        primary_path = primary.get("source_path")

        # Only generate description for primary files
        if primary_path != source_path:
            continue

        # Parse canonical timestamp from merged_metadata (Bug 3 fix)
        # This is the earliest timestamp across all sources
        merged_metadata = group.get("merged_metadata", {})
        canonical_ts: Optional[datetime] = None
        canonical_ts_str = merged_metadata.get("timestamp")
        if canonical_ts_str:
            try:
                canonical_ts = datetime.fromisoformat(
                    canonical_ts_str.replace("Z", "+00:00")
                )
            except (ValueError, AttributeError):
                pass

        # Build primary source entry with platform/service mapping
        primary_processor = primary.get("processor", "Unknown")
        primary_platform, primary_service = get_platform_service(primary_processor)

        # Get primary context from the primary entry's own context (not merged_metadata)
        # The primary's context is stored alongside its processor/source_path in the manifest
        primary_context = primary.get("context", {})

        # Use create_source_entry for consistent field normalization:
        # - caption fallback to content
        # - timestamp parsing (Z handling)
        # - consistent field mapping
        primary_entry = create_source_entry(
            processor=primary_platform,
            metadata=primary_context,
            is_primary=True,
            service=primary_service,
        )

        # Normalize primary timestamp to canonical (Bug 3 fix)
        if canonical_ts is not None:
            primary_entry.timestamp = canonical_ts

        # Build secondary source entries
        # Don't filter same-processor entries here - let build_image_description
        # handle context folding for same-source entries
        secondary_entries = []

        for sec in group.get("secondary", []):
            sec_processor = sec.get("processor", "Unknown")
            sec_platform, sec_service = get_platform_service(sec_processor)
            sec_context = sec.get("context", {})

            # Use create_source_entry for consistent field normalization
            entry = create_source_entry(
                processor=sec_platform,
                metadata=sec_context,
                is_primary=False,
                service=sec_service or sec_context.get("service", ""),
            )

            # Normalize secondary timestamp to canonical (Bug 3 fix)
            if canonical_ts is not None:
                entry.timestamp = canonical_ts

            secondary_entries.append(entry)

        # Build the formatted description with reference_timestamp for date suppression
        # (Bug 4 fix: suppress dates that match the EXIF-written date)
        return build_image_description(
            primary=primary_entry,
            secondary=secondary_entries,
            reference_timestamp=canonical_ts,
        )

    # Not in manifest or not a primary file
    return None


def get_secondary_sources_for_hash(
    manifest: Dict[str, Any],
    content_hash: str,
    primary_processor: str,
) -> List[SourceEntry]:
    """Get secondary sources for a content hash.

    Looks up the duplicate group by content hash and returns all secondary
    sources. Uses platform/service mapping for consistent formatting.

    Note: This function no longer filters out same-processor entries.
    The description builder handles context folding and deduplication.

    Args:
        manifest: Deduplication manifest.
        content_hash: Content hash to look up.
        primary_processor: Processor name of the primary file (used for
            platform/service mapping).

    Returns:
        List of SourceEntry objects for secondary sources.
    """
    duplicates = manifest.get("duplicates", {})

    # Look up by content hash (exact match groups use hash as key)
    group = duplicates.get(content_hash)

    # Also check perceptual groups if not found
    if group is None:
        for key, grp in duplicates.items():
            if key.startswith("perceptual_"):
                primary = grp.get("primary", {})
                if primary.get("content_hash") == content_hash:
                    group = grp
                    break
                # Check secondaries too
                for sec in grp.get("secondary", []):
                    if sec.get("content_hash") == content_hash:
                        group = grp
                        break
                if group:
                    break

    if group is None:
        return []

    # Build secondary source entries with platform/service mapping
    # Don't filter same-processor entries - let build_image_description
    # handle context folding
    entries = []

    for sec in group.get("secondary", []):
        sec_processor = sec.get("processor", "Unknown")
        sec_platform, sec_service = get_platform_service(sec_processor)
        sec_context = sec.get("context", {})

        # Use create_source_entry for consistent field normalization
        entry = create_source_entry(
            processor=sec_platform,
            metadata=sec_context,
            is_primary=False,
            service=sec_service or sec_context.get("service", ""),
        )

        entries.append(entry)

    return entries


def get_primary_source_for_hash(
    manifest: Dict[str, Any],
    content_hash: str,
) -> Optional[SourceEntry]:
    """Get the primary source entry for a content hash.

    Looks up the duplicate group by content hash and returns the primary
    source as a SourceEntry. Used for filtering secondary sources.

    Args:
        manifest: Deduplication manifest.
        content_hash: Content hash to look up.

    Returns:
        SourceEntry for the primary source, or None if not found.
    """
    duplicates = manifest.get("duplicates", {})

    # Look up by content hash (exact match groups use hash as key)
    group = duplicates.get(content_hash)

    # Also check perceptual groups if not found
    if group is None:
        for key, grp in duplicates.items():
            if key.startswith("perceptual_"):
                primary = grp.get("primary", {})
                if primary.get("content_hash") == content_hash:
                    group = grp
                    break
                # Check best_quality
                best = grp.get("best_quality", {})
                if best.get("content_hash") == content_hash:
                    group = grp
                    break
                # Check secondaries too
                for sec in grp.get("secondary", []):
                    if sec.get("content_hash") == content_hash:
                        group = grp
                        break
                if group:
                    break

    if group is None:
        return None

    # Get primary entry
    primary = group.get("primary", {})
    if not primary:
        return None

    primary_processor = primary.get("processor", "Unknown")
    primary_platform, primary_service = get_platform_service(primary_processor)
    primary_context = primary.get("context", {})

    return create_source_entry(
        processor=primary_platform,
        metadata=primary_context,
        is_primary=True,
        service=primary_service,
    )


def get_merged_metadata_for_hash(
    manifest: Dict[str, Any],
    content_hash: str,
) -> Optional[Dict[str, Any]]:
    """Get merged metadata for a content hash from all duplicate sources.

    When a file is part of a duplicate group, this returns the merged metadata
    that combines information from all sources:
    - timestamp: Earliest occurrence across all sources (primary attribution)
    - gps: First non-zero GPS coordinates found
    - camera_info: Most detailed camera information
    - people: Union of all people tags
    - albums: All albums with source attribution
    - provenance: List of all source processors and paths

    This enables the "super-image" pattern where the best quality file is
    outputted with the earliest timestamp and merged metadata from all sources.

    Args:
        manifest: Deduplication manifest.
        content_hash: Content hash to look up.

    Returns:
        Merged metadata dictionary if file is in a duplicate group, None otherwise.
    """
    duplicates = manifest.get("duplicates", {})

    # Look up by content hash (exact match groups use hash as key)
    group = duplicates.get(content_hash)

    # Also check perceptual groups if not found
    if group is None:
        for key, grp in duplicates.items():
            if key.startswith("perceptual_"):
                # Check best_quality first (this is the file that will be copied)
                best = grp.get("best_quality", {})
                if best.get("content_hash") == content_hash:
                    group = grp
                    break
                # Check primary
                primary = grp.get("primary", {})
                if primary.get("content_hash") == content_hash:
                    group = grp
                    break
                # Check secondaries
                for sec in grp.get("secondary", []):
                    if sec.get("content_hash") == content_hash:
                        group = grp
                        break
                if group:
                    break

    if group is None:
        return None

    return group.get("merged_metadata")


def get_canonical_timestamp(
    dedup_manifest: Optional[Dict[str, Any]],
    content_hash: Optional[str],
    local_timestamp: Optional[str],
) -> Optional[str]:
    """
    Resolve canonical timestamp, preferring merged earliest from dedup manifest.

    Args:
        dedup_manifest: Dedup manifest (may be None).
        content_hash: Content hash of the file (may be None if unavailable).
        local_timestamp: Processor-provided timestamp.

    Returns:
        Canonical timestamp string or None.
    """
    if dedup_manifest and content_hash:
        merged = get_merged_metadata_for_hash(dedup_manifest, content_hash)
        if merged:
            merged_ts = merged.get("timestamp")
            if merged_ts:
                return merged_ts
    return local_timestamp


def get_secondary_reference(
    manifest: Dict[str, Any],
    source_path: str,
    output_base: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Build reference dict for a secondary file.

    When a file is skipped as a secondary duplicate, this function builds
    a reference to its canonical location for inclusion in metadata.json.

    Args:
        manifest: Deduplication manifest.
        source_path: Path to the secondary file.
        output_base: Optional base output path for computing relative paths.

    Returns:
        Reference dictionary with canonical location info, or None if file
        is not a secondary in any duplicate group.

    Example return value:
        {
            "original_filename": "story_123.jpg",
            "deduplicated": True,
            "canonical_location": "../google_photos/media/IMG_001.jpg",
            "canonical_processor": "Google Photos",
            "original_context": {...}
        }
    """
    for group in manifest.get("duplicates", {}).values():
        primary = group.get("primary", {})
        primary_path = primary.get("source_path")
        primary_processor = primary.get("processor", "Unknown")

        for secondary in group.get("secondary", []):
            if secondary.get("source_path") == source_path:
                # This file is a secondary duplicate
                ref = {
                    "original_filename": Path(source_path).name,
                    "deduplicated": True,
                    "canonical_location": primary_path,
                    "canonical_processor": primary_processor,
                    "original_context": secondary.get("context", {}),
                }

                # Compute relative path if output_base provided
                if output_base and primary_path:
                    try:
                        primary_as_path = Path(primary_path)
                        # If primary is also relative to output base, compute relative path
                        rel_path = primary_as_path.relative_to(output_base)
                        ref["canonical_location"] = str(rel_path)
                    except ValueError:
                        # Not relative, keep absolute path
                        pass

                return ref

    # Not a secondary file
    return None


def build_dedup_references(
    manifest: Dict[str, Any],
    skipped_files: List[str],
    processor_name: str,
    output_base: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Build list of dedup references for skipped secondary files.

    Creates reference entries for all files that were skipped during
    processing because they are secondary duplicates.

    Args:
        manifest: Deduplication manifest.
        skipped_files: List of source paths that were skipped.
        processor_name: Name of the processor for context.
        output_base: Optional base output path for relative paths.

    Returns:
        List of reference dictionaries for each skipped file.
    """
    references = []

    for source_path in skipped_files:
        ref = get_secondary_reference(manifest, source_path, output_base)
        if ref:
            # Add processor context
            ref["skipped_by_processor"] = processor_name
            references.append(ref)

    return references


def save_dedup_metadata(
    manifest: Dict[str, Any],
    skipped_files: List[str],
    processor_name: str,
    output_dir: Path,
    metadata_filename: str = "dedup_references.json",
) -> None:
    """Save deduplication reference metadata to the output directory.

    Creates a JSON file containing references for all skipped secondary files,
    allowing users to trace where the canonical copies are located.

    Args:
        manifest: Deduplication manifest.
        skipped_files: List of source paths that were skipped.
        processor_name: Name of the processor.
        output_dir: Output directory where references file will be saved.
        metadata_filename: Name of the output JSON file.
    """
    if not skipped_files:
        return

    references = build_dedup_references(
        manifest=manifest,
        skipped_files=skipped_files,
        processor_name=processor_name,
        output_base=output_dir,
    )

    if not references:
        return

    output_path = Path(output_dir) / metadata_filename
    output_path.parent.mkdir(parents=True, exist_ok=True)

    dedup_data = {
        "version": "1.0",
        "processor": processor_name,
        "total_skipped": len(references),
        "deduplicated_files": references,
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(dedup_data, f, indent=2, ensure_ascii=False)

    logger.info(f"Saved {len(references)} dedup references to {output_path}")
