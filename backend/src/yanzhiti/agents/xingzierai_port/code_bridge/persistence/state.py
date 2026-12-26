# -*- coding: utf-8 -*-
"""State persistence for CODE Bridge."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class BridgeState:
    """Persistent state of the bridge."""
    connection_state: str = "disconnected"
    last_connected: Optional[str] = None
    last_disconnected: Optional[str] = None
    total_connections: int = 0
    total_disconnections: int = 0
    total_messages_sent: int = 0
    total_messages_received: int = 0
    unconfirmed_messages: List[str] = field(default_factory=list)
    active_channels: List[str] = field(default_factory=list)
    errors_count: int = 0
    last_error: Optional[str] = None
    uptime_seconds: float = 0.0
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BridgeState":
        return cls(**data)


@dataclass
class MessageRecord:
    """Record of a message for persistence."""
    message_id: str
    message_type: str
    timestamp: str
    payload_summary: str
    confirmed: bool = False


class StatePersistence:
    """
    State persistence manager.
    
    Features:
    - Atomic file writes (write-then-rename)
    - Thread-safe operations
    - Automatic backup creation
    - State validation on load
    - Cleanup of old states
    """
    
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self.state_file = state_dir / "bridge_state.json"
        self.message_queue_file = state_dir / "unconfirmed_messages.json"
        self.metrics_file = state_dir / "metrics.json"
        
        self._lock = threading.RLock()
        self._state: Optional[BridgeState] = None
        
        self.state_dir.mkdir(parents=True, exist_ok=True)
    
    async def save_state(self, state: BridgeState) -> bool:
        """Atomically save the current bridge state."""
        with self._lock:
            try:
                temp_file = self.state_file.with_suffix(".tmp")
                
                data = state.to_dict()
                data["saved_at"] = datetime.now(timezone.utc).isoformat()
                
                temp_file.write_text(
                    json.dumps(data, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                temp_file.replace(self.state_file)
                
                self._state = state
                
                logger.debug(f"State saved successfully")
                return True
                
            except Exception as e:
                logger.error(f"Failed to save state: {e}")
                return False
    
    async def load_state(self) -> Optional[BridgeState]:
        """Load and validate the persisted state."""
        with self._lock:
            if not self.state_file.exists():
                logger.info("No existing state file found")
                return None
            
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                
                if not self._validate_state_data(data):
                    logger.warning("Invalid state data found, starting fresh")
                    await self._backup_invalid_state(data)
                    return None
                
                import dataclasses
                field_names = {f.name for f in dataclasses.fields(BridgeState)}
                filtered_data = {k: v for k, v in data.items() if k in field_names}
                
                state = BridgeState.from_dict(filtered_data)
                self._state = state
                
                logger.debug("State loaded successfully")
                return state
                
            except json.JSONDecodeError as e:
                logger.error(f"Failed to parse state file: {e}")
                return None
            except Exception as e:
                logger.error(f"Failed to load state: {e}")
                return None
    
    async def add_unconfirmed_message(self, record: MessageRecord) -> bool:
        """Add an unconfirmed message to persistent storage."""
        with self._lock:
            try:
                messages = await self._load_unconfirmed_messages()
                messages.append({
                    "message_id": record.message_id,
                    "message_type": record.message_type,
                    "timestamp": record.timestamp,
                    "payload_summary": record.payload_summary,
                    "confirmed": record.confirmed,
                })
                
                await self._save_unconfirmed_messages(messages)
                return True
                
            except Exception as e:
                logger.error(f"Failed to add unconfirmed message: {e}")
                return False
    
    async def confirm_message(self, message_id: str) -> bool:
        """Mark a message as confirmed and remove from unconfirmed list."""
        with self._lock:
            try:
                messages = await self._load_unconfirmed_messages()
                updated = [m for m in messages if m.get("message_id") != message_id]
                
                if len(updated) < len(messages):
                    await self._save_unconfirmed_messages(updated)
                    logger.debug(f"Confirmed message {message_id}")
                    return True
                else:
                    logger.warning(f"Message {message_id} not in unconfirmed queue")
                    return False
                    
            except Exception as e:
                logger.error(f"Failed to confirm message: {e}")
                return False
    
    async def get_unconfirmed_count(self) -> int:
        """Get count of unconfirmed messages."""
        messages = await self._load_unconfirmed_messages()
        return len(messages)
    
    async def clear_unconfirmed_messages(self) -> bool:
        """Clear all unconfirmed messages."""
        with self._lock:
            try:
                await self._save_unconfirmed_messages([])
                logger.info("Cleared all unconfirmed messages")
                return True
            except Exception as e:
                logger.error(f"Failed to clear unconfirmed messages: {e}")
                return False
    
    async def update_metrics(self, metrics: Dict[str, Any]) -> bool:
        """Update and persist performance metrics."""
        try:
            existing_metrics = {}
            
            if self.metrics_file.exists():
                try:
                    existing_metrics = json.loads(
                        self.metrics_file.read_text(encoding="utf-8")
                    )
                except:
                    pass
            
            existing_metrics.update(metrics)
            existing_metrics["updated_at"] = datetime.now(timezone.utc).isoformat()
            
            temp_file = self.metrics_file.with_suffix(".tmp")
            temp_file.write_text(
                json.dumps(existing_metrics, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            temp_file.replace(self.metrics_file)
            
            return True
            
        except Exception as e:
            logger.error(f"Failed to update metrics: {e}")
            return False
    
    async def _load_unconfirmed_messages(self) -> List[Dict]:
        """Load unconfirmed messages from storage."""
        if not self.message_queue_file.exists():
            return []
        
        try:
            data = json.loads(self.message_queue_file.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except:
            return []
    
    async def _save_unconfirmed_messages(self, messages: List[Dict]):
        """Save unconfirmed messages to storage atomically."""
        temp_file = self.message_queue_file.with_suffix(".tmp")
        temp_file.write_text(
            json.dumps(messages, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        temp_file.replace(self.message_queue_file)
    
    def _validate_state_data(self, data: Dict[str, Any]) -> bool:
        """Validate loaded state data integrity."""
        required_fields = ["connection_state"]
        
        for field_name in required_fields:
            if field_name not in data:
                return False
        
        valid_states = [
            "disconnected", "connecting", "connected",
            "degraded", "reconnecting", "error"
        ]
        
        if data.get("connection_state") not in valid_states:
            return False
        
        return True
    
    async def _backup_invalid_state(self, data: Dict[str, Any]):
        """Backup invalid state file before discarding."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_file = self.state_dir / f"invalid_state_{timestamp}.json"
        
        try:
            backup_file.write_text(
                json.dumps(data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            logger.info(f"Backed up invalid state to {backup_file}")
        except Exception as e:
            logger.warning(f"Failed to backup invalid state: {e}")
    
    async def cleanup_old_states(self, max_age_days: int = 7):
        """Remove old state backups beyond max age."""
        cutoff_time = time.time() - (max_age_days * 24 * 3600)
        
        for backup_file in self.state_dir.glob("invalid_state_*.json"):
            try:
                if backup_file.stat().st_mtime < cutoff_time:
                    backup_file.unlink()
            except Exception:
                pass
    
    def get_state_info(self) -> Dict[str, Any]:
        """Get information about persisted state files."""
        return {
            "state_file_exists": self.state_file.exists(),
            "state_file_size": self.state_file.stat().st_size if self.state_file.exists() else 0,
            "unconfirmed_file_exists": self.message_queue_file.exists(),
            "metrics_file_exists": self.metrics_file.exists(),
        }
