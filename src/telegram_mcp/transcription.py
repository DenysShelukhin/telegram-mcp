"""Explicitly enabled, bounded OpenAI voice transcription. No automatic fallback."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import ssl
import threading
import time
from typing import Any

from telegram_core.files import MAX_BYTES, FileError
from telegram_core.errors import TelegramOperationError
from telegram_core.voice_audio import VoiceAudioError, opus_duration
from .policy import Capability

MODEL = 'gpt-transcribe'
RESERVATION_MICRO_USD = 5000  # $0.005 for <=60s; current list price $0.0045/min.
MAX_POC_MICRO_USD = 100000
CACHE_SECONDS = 86400
_SLOTS = threading.BoundedSemaphore(1)


def setting(name: str, default: int, low: int, high: int) -> int:
    value = int(os.environ.get('TELEGRAM_TRANSCRIPTION_' + name, str(default)))
    if not low <= value <= high:
        raise TranscriptionError('transcription_configuration_error')
    return value


def configured_budget() -> int:
    # Raising the approved ceiling is an explicit operator action, never an auto top-up.
    ceiling = setting('APPROVED_MAX_MICRO_USD', MAX_POC_MICRO_USD, 0, 1000000000)
    return setting('BUDGET_MICRO_USD', 0, 0, ceiling)


def quote(duration: float) -> int:
    return max(1, math.ceil(duration / 60)) * RESERVATION_MICRO_USD


class TranscriptionError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class TranscriptStore:
    def __init__(self, path: Path, *, janitor: bool = True):
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = path
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError('transcription_database_not_regular')
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        with self.connect() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS transcriptions (
              account TEXT NOT NULL, chat_id TEXT NOT NULL, message_id TEXT NOT NULL,
              sha TEXT NOT NULL, status TEXT NOT NULL, reserved INTEGER NOT NULL,
              transcript TEXT, language TEXT, expires REAL,
              PRIMARY KEY(account,chat_id,message_id))''')
            # Keep the original nine-column table intact: the previous release
            # uses positional INSERT and must remain usable after rollback.
            c.execute('''CREATE TABLE IF NOT EXISTS transcription_metadata (
              account TEXT, chat_id TEXT, message_id TEXT, audio_binding TEXT,
              completed_at REAL, provider TEXT, model TEXT,
              audio_seconds REAL, size_bytes INTEGER,
              PRIMARY KEY(account,chat_id,message_id))''')
        path.chmod(0o600)
        self._stop = threading.Event()
        if janitor:
            threading.Thread(target=self._clean_loop, daemon=True).start()
        atexit.register(self.close)

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=5)
        try:
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA secure_delete=ON')
            with c:
                yield c
        finally:
            c.close()

    def cleanup(self):
        with self.connect() as c:
            c.execute("UPDATE transcriptions SET transcript=NULL, language=NULL, status='expired' WHERE expires IS NOT NULL AND expires<=? AND status='completed'", (time.time(),))

    def _clean_loop(self):
        while not self._stop.wait(60):
            self.cleanup()

    def close(self):
        self._stop.set()

    def lookup(self, account, chat, message, binding):
        self.cleanup()
        with self.connect() as c:
            row = c.execute('''SELECT t.*,m.audio_binding,m.completed_at,m.provider,m.model,m.audio_seconds,m.size_bytes
              FROM transcriptions t LEFT JOIN transcription_metadata m
              USING(account,chat_id,message_id)
              WHERE t.account=? AND t.chat_id=? AND t.message_id=?''', (account,chat,message)).fetchone()
        if row and row['audio_binding'] == binding:
            return dict(row)
        return None

    def reserve(self, account, chat, message, sha, budget, amount=RESERVATION_MICRO_USD, binding=None, duration=None, size_bytes=None):
        self.cleanup()
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT * FROM transcriptions WHERE account=? AND chat_id=? AND message_id=?', (account,chat,message)).fetchone()
            if row:
                if row['sha'] != sha:
                    raise TranscriptionError('message_audio_changed')
                if row['status'] == 'completed':
                    if binding:
                        c.execute('''INSERT INTO transcription_metadata(account,chat_id,message_id,audio_binding,provider,model,audio_seconds,size_bytes)
                          VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(account,chat_id,message_id)
                          DO UPDATE SET audio_binding=excluded.audio_binding,
                          audio_seconds=excluded.audio_seconds,size_bytes=excluded.size_bytes''', (account,chat,message,binding,'openai',MODEL,duration,size_bytes))
                    return dict(row)
                raise TranscriptionError('cache_expired_no_rebill' if row['status']=='expired' else 'request_already_reserved_no_rebill')
            total = c.execute('SELECT COALESCE(SUM(reserved),0) FROM transcriptions').fetchone()[0]
            if total + amount > budget:
                raise TranscriptionError('transcription_budget_exhausted')
            c.execute("INSERT INTO transcriptions VALUES (?,?,?,?,'reserved',?,NULL,NULL,NULL)", (account,chat,message,sha,amount))
            c.execute('INSERT OR REPLACE INTO transcription_metadata VALUES (?,?,?,?,NULL,?,?,?,?)', (account,chat,message,binding,'openai',MODEL,duration,size_bytes))
        return None

    def complete(self, account, chat, message, text, language):
        with self.connect() as c:
            now = time.time()
            ttl = setting('CACHE_TTL_SECONDS', CACHE_SECONDS, 60, 31536000)
            c.execute("UPDATE transcriptions SET status='completed', transcript=?,language=?,expires=? WHERE account=? AND chat_id=? AND message_id=? AND status='reserved'", (text,language,now+ttl,account,chat,message))
            c.execute('UPDATE transcription_metadata SET completed_at=? WHERE account=? AND chat_id=? AND message_id=?', (now,account,chat,message))


def openai_transcribe(data: bytes, key: str) -> tuple[str, str | None]:
    timeout = setting('PROVIDER_TIMEOUT_SECONDS', 120, 1, 600)
    boundary = 'telegram-voice-' + secrets.token_hex(16)
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{MODEL}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="voice.ogg"\r\nContent-Type: audio/ogg\r\n\r\n').encode() + data + f'\r\n--{boundary}--\r\n'.encode()
    conn = http.client.HTTPSConnection('api.openai.com',443,timeout=timeout,context=ssl.create_default_context())
    try:
        started = time.monotonic()
        conn.request('POST','/v1/audio/transcriptions',body,{'Authorization':'Bearer '+key,'Content-Type':'multipart/form-data; boundary='+boundary})
        if conn.sock:
            conn.sock.settimeout(max(.1,timeout-(time.monotonic()-started)))
        response=conn.getresponse()
        if response.status != 200:
            codes={400:'provider_invalid_request',401:'provider_auth_failed',403:'provider_access_denied',404:'provider_model_unavailable',413:'provider_size_limit',429:'provider_rate_or_quota_limit'}
            raise TranscriptionError(codes.get(response.status,'provider_http_error'))
        result=bytearray()
        while len(result)<=512*1024:
            remaining=timeout-(time.monotonic()-started)
            if remaining<=0:
                raise TranscriptionError('provider_timeout_ambiguous')
            if conn.sock: conn.sock.settimeout(remaining)
            chunk=response.read1(min(65536,512*1024+1-len(result)))
            if not chunk: break
            result.extend(chunk)
        if len(result)>512*1024:
            raise TranscriptionError('provider_response_limit')
        value=json.loads(result)
        text=value.get('text')
        if not isinstance(text,str) or not text.strip():
            raise TranscriptionError('provider_empty_or_invalid_transcript')
        language=None
        languages=value.get('languages')
        if isinstance(languages,list) and len(languages)==1 and isinstance(languages[0],dict):
            code=languages[0].get('code')
            if isinstance(code,str) and re.fullmatch('[a-z]{2,3}',code): language=code
        return text,language
    except TranscriptionError:
        raise
    except TimeoutError:
        raise TranscriptionError('provider_timeout_ambiguous') from None
    except Exception:
        raise TranscriptionError('provider_failure_ambiguous') from None
    finally:
        conn.close()


class TranscriptionService:
    def __init__(self, telegram, *, store_path: Path | None = None, provider=None):
        self.telegram=telegram
        self.store_path=store_path or Path(os.environ.get('TELEGRAM_MCP_STATE_ROOT','/var/lib/telegram-mcp'))/'app'/'transcriptions.sqlite3'
        self.provider=provider or openai_transcribe
        self.store=None
        self._lock=threading.Lock()

    def transcribe(self, account: str, chat_id: str, message_id: str, *, expected_binding: str | None = None) -> dict[str,Any]:
        self.telegram._policy.require(account,Capability.READ)
        result={'account':account,'chat_id':chat_id,'message_id':message_id,
                'transcription_provider':'openai','model':MODEL,'processing_status':'failed',
                'transcript':None,'replayed':False}
        try:
            for value in (chat_id,message_id):
                if not isinstance(value,str) or str(int(value))!=value or int(value)==0:
                    raise TranscriptionError('invalid_message_identifier')
            if int(message_id)<0:
                raise TranscriptionError('invalid_message_identifier')
            key_path=os.environ.get('TELEGRAM_TRANSCRIPTION_API_KEY_FILE')
            budget=configured_budget()
            maximum_seconds = setting('MAX_SECONDS', 3600, 1, 86400)
            setting('CACHE_TTL_SECONDS', CACHE_SECONDS, 60, 31536000)
            setting('PROVIDER_TIMEOUT_SECONDS', 120, 1, 600)
            if not key_path or not budget:
                raise TranscriptionError('transcription_not_configured')
            with os.fdopen(os.open(key_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'r', encoding='ascii') as secret:
                mode=os.fstat(secret.fileno()).st_mode
                if not stat.S_ISREG(mode) or mode & 0o077:
                    raise TranscriptionError('transcription_key_permissions_invalid')
                key=secret.read(4097).strip()
            if not key or len(key)>4096 or any(ord(c)<=32 or ord(c)>126 for c in key):
                raise TranscriptionError('transcription_key_invalid')
            with self.telegram._adapter(account,Capability.READ) as a:
                raw=a._call('transcribe_voice_message',lambda:a._require_client().call_method('getMessage',params={'chat_id':int(chat_id),'message_id':int(message_id)}))
                if str(raw.get('chat_id'))!=chat_id or str(raw.get('id'))!=message_id:
                    raise TranscriptionError('voice_message_binding_mismatch')
                if (raw.get('content') or {}).get('@type')!='messageVoiceNote':
                    raise TranscriptionError('message_is_not_voice_note')
                message=a._normalize_message(raw)
                if len(message.attachments)!=1:
                    raise TranscriptionError('voice_attachment_unavailable')
                binding = message.attachments[0].attachment_id
                if expected_binding is not None and binding != expected_binding:
                    raise TranscriptionError('message_audio_changed')
                max_bytes = setting('MAX_BYTES', MAX_BYTES, 1, MAX_BYTES)
                if message.attachments[0].size_bytes > max_bytes:
                    raise TranscriptionError('voice_size_limit')
                info,data=a.download_attachment(chat_id,message_id,message.attachments[0].attachment_id)
                if not data or len(data)>max_bytes:
                    raise TranscriptionError('voice_size_limit')
                result.update(sender_id=message.sender_id,message_date=message.date,
                    duration_seconds=raw['content']['voice_note'].get('duration'),audio_sha256=info.sha256,size_bytes=len(data))
            # Release the TDLib account session/lock before any external request.
            duration=opus_duration(data,maximum_seconds=maximum_seconds)
            amount=quote(duration)
            if not _SLOTS.acquire(blocking=False):
                raise TranscriptionError('transcription_busy')
            try:
                with self._lock:
                    if self.store is None: self.store=TranscriptStore(self.store_path)
                cached=self.store.reserve(account,chat_id,message_id,info.sha256,budget,amount,binding,duration,len(data))
                if cached:
                    text,language=cached['transcript'],cached['language']
                    result['replayed']=True
                else:
                    text,language=self.provider(data,key)
                    if not isinstance(text,str) or not text.strip():
                        raise TranscriptionError('provider_empty_or_invalid_transcript')
                    self.store.complete(account,chat_id,message_id,text,language)
                result.update(processing_status='completed',transcript=text,
                    detected_language=language,validated_audio_seconds=duration,
                    reserved_micro_usd=0 if cached else amount,
                    structured_error=None)
            finally:
                _SLOTS.release()
        except (TranscriptionError,VoiceAudioError) as e:
            result['structured_error']={'code':e.code if isinstance(e,TranscriptionError) else str(e),'automatic_retry':False}
        except FileError as e:
            allowed = {"attachment_cleanup_required", "attachment_download_failed", "attachment_not_found",
                       "attachment_binding_mismatch", "file_size_limit", "attachment_download_incomplete",
                       "file_path_rejected", "attachment_size_mismatch", "file_size_or_type_rejected"}
            result['structured_error']={'code':str(e) if str(e) in allowed else 'voice_download_failed','automatic_retry':False}
        except TelegramOperationError:
            result['structured_error']={'code':'telegram_operation_failed','automatic_retry':False}
        except (ValueError,OSError):
            result['structured_error']={'code':'transcription_configuration_or_identifier_error','automatic_retry':False}
        except Exception:
            result['structured_error']={'code':'transcription_operation_failed','automatic_retry':False}
        return result
