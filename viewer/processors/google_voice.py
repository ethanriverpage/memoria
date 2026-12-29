"""Google Voice processor for Google Takeout exports."""

import hashlib
import logging
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional, Union

from bs4 import BeautifulSoup, Tag

from common.detection import find_google_path
from processors.google_voice.preprocess import GoogleVoicePreprocessor
from viewer.db.enums import MessageType, Platform
from .base import BaseProcessor, parse_utc
from .instagram import element_text
from .types import (
    AttachmentRef,
    MeIdentity,
    MISSING_TIMESTAMP,
    NormalizedConversation,
    NormalizedMessage,
)

logger = logging.getLogger(__name__)

_FILE = re.compile(
    r"(?:(?P<name>.*?) - Text|Group Conversation) - \d{4}-\d\d-\d\dT\d\d_\d\d_\d\dZ.*\.html"
)
_ME = "Me"


@dataclass
class _Person:
    phone: str
    name: str
    
    @property
    def is_me(self) -> bool:
        return self.name == _ME
    
    @property
    def identifier(self) -> str:
        return self.phone or self.name


@dataclass
class _Page:
    """What is in one file, which is a part of a conversation."""
    
    file: Path
    name: str  # Of the other person, from the name of the file. Empty for groups
    is_group: bool
    participants: list[_Person] = field(default_factory=list)
    messages: list[tuple[_Person, Tag]] = field(default_factory=list)


class GoogleVoiceProcessor(BaseProcessor):
    """
    Processor for the text messages of Google Voice exports from Google Takeout.
    
    Structure, which may also be inside a Takeout/ folder:
    Voice/
    └── Calls/
        ├── {number or name} - Text - {time}.html
        ├── Group Conversation - {time}.html
        ├── {number or name} - Missed - {time}.html    # Calls and voicemails: not read
        └── {media files}
    """
    
    @property
    def platform_name(self) -> str:
        return "Google Voice"
    
    def detect(self, path: Path) -> tuple[bool, float]:
        """Detect a Google Voice export that has messages."""
        return (True, 1.0) if next(self._files(path), None) else (False, 0.0)
    
    def estimate_count(self, path: Path) -> int:
        """Count the messages without parsing them."""
        return sum(
            len(re.findall(rb'class="message"', self._read(file)))
            for file in self._files(path)
        )
    
    def get_me_identity(self, path: Path) -> MeIdentity | None:
        """Get the number of the owner, which is in messages that they sent."""
        for file in self._files(path):
            if b">Me<" not in self._read(file):
                continue
            for person, _ in self._parse(file).messages:
                if person.is_me and person.phone:
                    return MeIdentity(
                        platform=Platform.GOOGLE_VOICE,
                        identifier=self._normalize_phone(person.phone),
                    )
        return None
    
    def extract(
        self, path: Path
    ) -> Iterator[Union[NormalizedConversation, NormalizedMessage]]:
        """Extract from a Google Voice export."""
        me = self.get_me_identity(path)
        files = list(self._files(path))
        phones = self._find_phones(files)
        finder = self._make_finder(path)
        catalog = finder.build_media_catalog()
        
        for file in files:
            try:
                page = self._parse(file)
            except Exception as e:
                logger.warning(f"Failed to read a Google Voice conversation: {e}")
                continue
            if not page.messages:
                continue
            conversation = self._build_conversation(page, phones)
            yield conversation
            for person, element in page.messages:
                yield self._parse_message(
                    conversation, page, person, element, me, finder, catalog
                )
    
    @staticmethod
    def _files(path: Path) -> Iterator[Path]:
        """Find the files with messages, always in the same order."""
        try:
            files = sorted(find_google_path(path, "Voice", "Calls").iterdir())
        except OSError:
            return
        for file in files:
            if _FILE.fullmatch(file.name) and file.is_file():
                yield file
    
    @staticmethod
    def _read(file: Path) -> bytes:
        try:
            return file.read_bytes()
        except OSError as e:
            logger.warning(f"Failed to read a file of Google Voice: {e}")
            return b""
    
    @staticmethod
    def _make_finder(path: Path) -> GoogleVoicePreprocessor:
        """Return what finds media files on the command line. It writes nothing."""
        return GoogleVoicePreprocessor(path, Path(tempfile.gettempdir()) / "memoria-unused")
    
    def _parse(self, file: Path) -> _Page:
        """Read a file."""
        match = _FILE.fullmatch(file.name)
        assert match
        soup = BeautifulSoup(self._read(file), "html.parser")
        page = _Page(file, (match["name"] or "").strip(), match["name"] is None)
        listed = soup.find(class_="participants")
        if listed:
            page.participants = [self._person(c) for c in listed.find_all("cite")]
        for element in soup.find_all("div", class_="message"):
            page.messages.append((self._person(element.find("cite")), element))
        return page
    
    def _person(self, cite: Optional[Tag]) -> _Person:
        """Read who somebody is. Either part can be missing."""
        if cite is None:
            return _Person("", "")
        link = cite.find("a", class_="tel")
        name = cite.find(class_="fn")
        href = str(link.get("href") or "") if link else ""
        number = href.removeprefix("tel:").strip()
        return _Person(
            self._normalize_phone(number) if number else "",
            name.get_text(strip=True) if name else "",
        )
    
    def _find_phones(self, files: list[Path]) -> dict[str, str]:
        """
        Return the numbers of people by name, where a name has only one.
        
        A file with only sent messages has the name of the other person at most.
        """
        phones: dict[str, set[str]] = defaultdict(set)
        for file in files:
            try:
                page = self._parse(file)
            except Exception:  # Reported when the messages are read
                continue
            for person in [*page.participants, *(p for p, _ in page.messages)]:
                if person.phone and person.name and not person.is_me:
                    phones[person.name].add(person.phone)
        return {name: next(iter(found)) for name, found in phones.items() if len(found) == 1}
    
    def _build_conversation(
        self, page: _Page, phones: dict[str, str]
    ) -> NormalizedConversation:
        """Describe the conversation that a file is a part of."""
        senders = [person for person, _ in page.messages]
        people = {
            person.identifier: person
            for person in [*page.participants, *senders]
            if person.identifier and not person.is_me
        }
        if not page.is_group:
            # Whoever wrote is certain. Otherwise the file is named after them
            person = next(iter(people.values()), None)
            if person is None:
                is_number = re.fullmatch(r"\+?[\d\s().-]{3,}", page.name)
                phone = (
                    self._normalize_phone(page.name)
                    if is_number
                    else phones.get(page.name, "")
                )
                person = _Person(phone, "" if is_number else page.name or "Unknown")
            people = {person.identifier: person}
        
        # Groups have no ID, so a group is whoever is in it
        listed = sorted(p.identifier for p in page.participants if not p.is_me)
        members = sorted(filter(None, listed)) or sorted(people)
        key = f"group:{','.join(members)}" if page.is_group else next(iter(people))
        return NormalizedConversation(
            platform=Platform.GOOGLE_VOICE,
            platform_id=key,
            name=(
                ", ".join(people[m].name or m for m in members if m in people)
                or "Group chat"
                if page.is_group
                else None
            ),
            is_group=page.is_group,
            participant_identifiers=list(people),
            participant_display_names={
                identifier: person.name or identifier
                for identifier, person in people.items()
            },
        )
    
    def _parse_message(
        self,
        conversation: NormalizedConversation,
        page: _Page,
        person: _Person,
        element: Tag,
        me: Optional[MeIdentity],
        finder: GoogleVoicePreprocessor,
        catalog: dict[str, Path],
    ) -> NormalizedMessage:
        """Read a message."""
        quote = element.find("q")
        text = element_text(quote) if quote else ""
        time = element.find("abbr", class_="dt")
        timestamp = parse_utc(str(time.get("title") or "")) if time else None
        timestamp = timestamp or MISSING_TIMESTAMP
        
        sources = self._find_sources(element)
        attachments = []
        for source in sources:
            found = finder.find_media_file(source, catalog)
            name = found[1].name if found else Path(source).name
            attachments.append(
                AttachmentRef(
                    source_path=found[1] if found else page.file.parent / name,
                    original_filename=name,
                )
            )
        
        # Nothing in the export identifies a message, but its time is exact
        content = "\n".join([text, *sources])
        digest = hashlib.sha256(content.encode()).hexdigest()[:12]
        sender = "me" if person.is_me else person.identifier
        milliseconds = round(timestamp.timestamp() * 1000)
        identifier: Optional[str] = person.identifier or None
        if person.is_me:
            identifier = person.phone or (me.identifier if me else None)
        return NormalizedMessage(
            platform=Platform.GOOGLE_VOICE,
            platform_id=f"{conversation.platform_id}:{milliseconds}:{sender}:{digest}",
            conversation_id=conversation.platform_id,
            sender_identifier=identifier,
            timestamp=timestamp,
            message_type=(
                MessageType.MEDIA if attachments and not text else MessageType.TEXT
            ),
            text=text or None,
            is_from_me=person.is_me,
            attachments=attachments,
            raw_metadata={"sender_display_name": person.name}
            if person.name and not person.is_me
            else {},
        )
    
    @staticmethod
    def _find_sources(element: Tag) -> list[str]:
        """List the files of a message, which mostly have no extension."""
        sources = []
        for tag in element.find_all(["img", "video", "audio", "a"]):
            # Links in the text and the number of the sender are no files
            if tag.find_parent(["q", "cite"]):
                continue
            source = str(tag.get("href" if tag.name == "a" else "src") or "")
            if source and not re.match(r"[a-z][a-z+.-]*:|#", source, re.IGNORECASE):
                sources.append(source)
        return list(dict.fromkeys(sources))
