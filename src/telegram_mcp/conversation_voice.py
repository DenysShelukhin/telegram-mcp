"""Requested-history-only jobs in the existing private transcription database.

One daemon worker, no Telegram scan, provider retries, or message-body replica.
The deployment is a singleton; process-generation recovery never rebills an
uncertain reservation. The history request only waits a bounded time.
"""
from __future__ import annotations

import atexit
from datetime import datetime, timezone
import os
import secrets
import sqlite3
import threading
import time

from telegram_core.files import MAX_BYTES
from .policy import Capability
from .transcription import (TranscriptionService, TranscriptStore, TranscriptionError,
                            configured_budget, setting, MODEL)

_GENERATION = secrets.token_hex(16)


class ConversationVoice:
    def __init__(self, telegram):
        self.telegram = telegram
        self.engine = TranscriptionService(telegram)
        self.store = None
        self.error = None
        self.enabled = False
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        try:
            self.enabled = bool(configured_budget() and os.environ.get('TELEGRAM_TRANSCRIPTION_API_KEY_FILE'))
            if self.enabled or self.engine.store_path.exists():
                self.store = self.engine.store = TranscriptStore(self.engine.store_path)
                with self.store.connect() as c:
                    c.execute('''CREATE TABLE IF NOT EXISTS voice_jobs (
                      account TEXT, chat_id TEXT, message_id TEXT, binding TEXT NOT NULL,
                      status TEXT NOT NULL, error TEXT, created REAL, updated REAL, owner TEXT,
                      PRIMARY KEY(account,chat_id,message_id))''')
                    if self.enabled:
                        # A different process generation was terminated. Reserved work is
                        # ambiguous; the durable ledger forbids any second provider call.
                        c.execute('''UPDATE voice_jobs SET status='queued',owner=NULL
                          WHERE status='processing' AND COALESCE(owner,'')!=?''', (_GENERATION,))
                if self.enabled:
                    self._thread = threading.Thread(target=self._run, name='voice-transcription', daemon=True)
                    self._thread.start()
                    self._wake.set()
        except (OSError, sqlite3.Error):
            self.error = 'transcription_storage_unavailable'
        except (ValueError, TranscriptionError):
            self.error = 'transcription_configuration_error'
        atexit.register(self.close)

    def close(self):
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=.2)
        if self.store:
            self.store.close()

    def _run(self):
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            while not self._stop.is_set():
                try:
                    with self.store.connect() as c:
                        c.execute('BEGIN IMMEDIATE')
                        job = c.execute("SELECT * FROM voice_jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
                        if job is None:
                            break
                        c.execute("UPDATE voice_jobs SET status='processing',owner=?,updated=? WHERE account=? AND chat_id=? AND message_id=?", (_GENERATION,time.time(),job['account'],job['chat_id'],job['message_id']))
                    # No account/session/SQLite lock is held while waiting on OpenAI.
                    cached = self.store.lookup(job['account'],job['chat_id'],job['message_id'],job['binding'])
                    if cached:
                        code = 'cache_expired_no_rebill' if cached['status']=='expired' else 'request_already_reserved_no_rebill'
                        result = {'processing_status':'completed' if cached['status']=='completed' else 'failed',
                                  'structured_error':None if cached['status']=='completed' else {'code':code}}
                    else:
                        result = self.engine.transcribe(job['account'],job['chat_id'],job['message_id'], expected_binding=job['binding'])
                    error = (result.get('structured_error') or {}).get('code')
                    with self.store.connect() as c:
                        c.execute("UPDATE voice_jobs SET status=?,error=?,updated=? WHERE account=? AND chat_id=? AND message_id=?", (result['processing_status'],error,time.time(),job['account'],job['chat_id'],job['message_id']))
                except Exception:
                    # Storage failure cannot trigger an automatic second provider attempt.
                    # Leave the job processing; a later snapshot exposes the storage error,
                    # and restart recovery consults the retained reservation.
                    self.error = 'transcription_worker_or_storage_failed'
                    break

    @staticmethod
    def _failed(code):
        return {'transcription_status':'failed', 'transcript':None,
                'transcription_cached':False,
                'transcription_error':{'code':code,'automatic_retry':False}}

    def _snapshot(self, item, start):
        if self.error:
            return self._failed(self.error)
        attachments = item.get('attachments') or []
        if len(attachments) != 1:
            return self._failed('voice_attachment_unavailable')
        binding = attachments[0]['attachment_id']
        key = (item['account'], item['chat_id'], item['message_id'])
        if self.store:
            row = self.store.lookup(*key, binding)
            if row:
                if row['status'] == 'completed':
                    completed = row['completed_at'] or (row['expires'] - 86400)
                    return {'transcription_status':'completed', 'transcript':row['transcript'],
                            'transcription_language':row['language'], 'transcription_cached':True,
                            'transcription_provider':row['provider'] or 'openai',
                            'transcription_model':row['model'] or MODEL,
                            'transcription_date':datetime.fromtimestamp(completed, timezone.utc).isoformat(),
                            'audio_sha256':row['sha'], 'transcription_error':None,
                            'validated_audio_seconds':row['audio_seconds'],
                            'size_bytes':row['size_bytes'],
                            'transcription_reserved_micro_usd':row['reserved']}
                if row['status']=='expired':
                    return self._failed('cache_expired_no_rebill')
            if attachments[0].get('size_bytes', 0) > setting('MAX_BYTES',MAX_BYTES,1,MAX_BYTES):
                return self._failed('voice_size_limit')
            with self.store.connect() as c:
                c.execute('BEGIN IMMEDIATE')
                job = c.execute('SELECT * FROM voice_jobs WHERE account=? AND chat_id=? AND message_id=?', key).fetchone()
                if job:
                    if job['binding'] != binding:
                        return self._failed('message_audio_changed')
                    if job['status']=='failed':
                        return self._failed(job['error'] or 'transcription_failed')
                    if job['status'] == 'completed':
                        # Completion can race the lookup preceding this transaction.
                        cached = c.execute(
                            "SELECT 1 FROM transcriptions JOIN transcription_metadata USING(account,chat_id,message_id) "
                            "WHERE account=? AND chat_id=? AND message_id=? AND audio_binding=? "
                            "AND status='completed' AND transcript IS NOT NULL", (*key, binding)
                        ).fetchone()
                        if not cached:
                            return self._failed('transcription_cache_missing_no_rebill')
                    return {'transcription_status':job['status'] if job['status'] in ('queued','processing') else 'processing',
                            'transcript':None,'transcription_cached':False, 'transcription_error':None}
                if start and self.enabled:
                    if row:
                        return self._failed('request_already_reserved_no_rebill')
                    count = c.execute("SELECT COUNT(*) FROM voice_jobs WHERE status IN ('queued','processing')").fetchone()[0]
                    if count >= setting('MAX_PENDING', 100, 1, 10000):
                        return self._failed('transcription_queue_full')
                    now = time.time()
                    c.execute("INSERT OR IGNORE INTO voice_jobs VALUES (?,?,?,?,'queued',NULL,?,?,NULL)", (*key,binding,now,now))
                    self._wake.set()
                    return {'transcription_status':'queued','transcript':None,'transcription_cached':False,'transcription_error':None}
        return {'transcription_status':'not_transcribed','transcript':None,'transcription_cached':False,
                'transcription_error':{'code':'transcription_not_configured','automatic_retry':False} if start else None}

    def snapshot(self, item, start=False):
        try:
            return self._snapshot(item,start)
        except (OSError,sqlite3.Error):
            return self._failed('transcription_storage_unavailable')
        except (ValueError,KeyError,TypeError):
            return self._failed('transcription_metadata_or_configuration_error')

    def enrich(self, history, *, start=True, wait=None):
        voices = []
        initial = {}
        for item in history['items']:
            if item['content_type'] != 'messageVoiceNote':
                item['text_source'] = 'telegram_text'
                continue
            item['text_source'] = 'speech_to_text'
            item.setdefault('duration_seconds', None)
            state = self.snapshot(item,start)
            initial[id(item)] = state['transcription_status']=='completed'
            item.update(state)
            voices.append(item)
        try:
            wait = setting('HISTORY_WAIT_SECONDS',2,0,20) if wait is None else wait
        except ValueError:
            wait = 0
        deadline = time.monotonic() + (wait if start else 0)
        while any(x['transcription_status'] in ('queued','processing') for x in voices) and time.monotonic()<deadline:
            self._stop.wait(min(.05,max(0,deadline-time.monotonic())))
            for item in voices:
                item.update(self.snapshot(item))
        for item in voices:
            if item['transcription_status']=='completed':
                item['text'] = item['transcript']
                item['transcription_cached'] = initial[id(item)]
        history['transcription_complete'] = all(x['transcription_status']=='completed' for x in voices)
        history['transcription_pending_count'] = sum(x['transcription_status'] in ('queued','processing') for x in voices)
        return history

    def single(self, account, chat, message):
        self.telegram._policy.require(account,Capability.READ)
        base = {'account':account,'chat_id':chat,'message_id':message,
                'transcription_provider':'openai','model':MODEL,'transcript':None,'replayed':False}
        try:
            if any(not isinstance(v,str) or str(int(v))!=v or int(v)==0 for v in (chat,message)) or int(message)<0:
                raise TranscriptionError('invalid_message_identifier')
            if not self.enabled and not self.store:
                raise TranscriptionError('transcription_not_configured')
            with self.telegram._adapter(account,Capability.READ) as a:
                raw = a._call('transcribe_voice_message',lambda:a._require_client().call_method('getMessage', params={'chat_id':int(chat),'message_id':int(message)}))
                if str(raw.get('chat_id'))!=chat or str(raw.get('id'))!=message:
                    raise TranscriptionError('voice_message_binding_mismatch')
                item = a._normalize_message(raw).to_dict()
            if item['content_type']!='messageVoiceNote':
                raise TranscriptionError('message_is_not_voice_note')
            self.enrich({'items':[item]},wait=setting('SINGLE_WAIT_SECONDS',10,0,20))
            base.update(processing_status=item['transcription_status'], transcript=item['transcript'],
                        replayed=item['transcription_cached'], structured_error=item['transcription_error'],
                        detected_language=item.get('transcription_language'), sender_id=item['sender_id'],
                        message_date=item['date'],duration_seconds=item['duration_seconds'],
                        audio_sha256=item.get('audio_sha256'),size_bytes=item.get('size_bytes'),
                        validated_audio_seconds=item.get('validated_audio_seconds'),
                        reserved_micro_usd=0 if item['transcription_cached'] else item.get('transcription_reserved_micro_usd',0))
            return base
        except TranscriptionError as e:
            code = e.code
        except Exception:
            code = 'telegram_operation_or_storage_failed'
        return {**base,'processing_status':'failed','structured_error':{'code':code,'automatic_retry':False}}
