from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sqlite3
import threading
import time

import pytest
from mcp import Client

from telegram_core.models import MessagePage
from telegram_core.files import verify_file
from telegram_mcp import transcription as tx
from telegram_mcp.conversation_voice import ConversationVoice
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService
from test_transcription import audio
from test_voice_search import make_adapter, voice, Result


@pytest.fixture
def conversation(tmp_path,monkeypatch,make_adapter):
    secret = tmp_path/'key'; secret.write_text('synthetic-key'); secret.chmod(0o600)
    monkeypatch.setenv('TELEGRAM_MCP_STATE_ROOT',str(tmp_path))
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_API_KEY_FILE',str(secret))
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_BUDGET_MICRO_USD','100000')
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_HISTORY_WAIT_SECONDS','0')
    adapters={}; messages={}; calls=[]; data={'audio':audio()}
    def provider(content,key):
        calls.append(len(content))
        return 'Синтетична мова. Тест.', 'uk'
    monkeypatch.setattr(tx,'openai_transcribe',provider)
    def factory(account):
        if account not in adapters:
            a=make_adapter(account=account)
            a.start=lambda:None; a.close=lambda:None
            a._client.call_method=lambda method,params:Result(voice(int(params['message_id']),int(params['chat_id'])))
            a.download_attachment=lambda *args:(verify_file(data['audio'],'voice.ogg','audio/ogg'),data['audio'])
            def get_messages(chat_id,*,limit=20,before_message_id=None):
                items=messages.get(chat_id,[])
                if before_message_id is not None:
                    items=items[next(i for i,m in enumerate(items) if m.message_id==before_message_id)+1:]
                return MessagePage(tuple(items[:limit]), items[limit-1].message_id if len(items)>limit else None)
            a.get_messages=get_messages
            a.search_messages=lambda *args,**kwargs:MessagePage(tuple(messages.get('42',[])),None)
            adapters[account]=a
        return adapters[account]
    service=TelegramService(factory)
    def populate(count=2,cid='42',text=True):
        a=factory('personal')
        items=[a._normalize_message(voice(10+i,int(cid),100+i)) for i in range(count)]
        if text:
            items.append(replace(items[-1],message_id='99',date='1970-01-01T00:03:20Z',
                                 content_type='messageText',text='Original Telegram text',attachments=(),duration_seconds=None))
        messages[cid]=sorted(items,key=lambda x:x.date,reverse=True)
        return messages[cid]
    def drain(cid='42'):
        deadline=time.monotonic()+10
        while True:
            result=service.get_messages(cid,limit=100,transcribe_voice=False)
            if not result['transcription_pending_count']:return result
            assert time.monotonic()<deadline,'job failed to finish'
            time.sleep(.01)
    yield service,populate,drain,calls,data,factory
    if service._voice_integration:service._voice_integration.close()


def test_mixed_history_cache_order_and_no_arbitrary_three_voice_limit(conversation):
    service,populate,drain,calls,_,_=conversation
    original=populate(10)
    first=service.get_messages('42',limit=100)
    assert len(first['items'])==11
    result=drain()
    assert result['transcription_complete'] and len(calls)==10
    assert [i['message_id'] for i in result['items']]==[m.message_id for m in original]
    assert result['items'][0]['text_source']=='telegram_text'
    for item in result['items'][1:]:
        assert item['content_type']=='messageVoiceNote' and item['duration_seconds']==12
        assert item['text']==item['transcript']=='Синтетична мова. Тест.'
        assert item['text_source']=='speech_to_text' and item['transcription_cached']
        assert item['transcription_language']=='uk' and item['transcription_date']
    service.get_messages('42',limit=100)
    assert len(calls)==10


def test_false_does_no_new_work_but_returns_existing_cache(conversation):
    service,populate,drain,calls,_,_=conversation
    populate(1)
    result=service.get_messages('42',transcribe_voice=False)
    assert result['items'][1]['transcription_status']=='not_transcribed' and not calls
    service.get_messages('42');drain()
    assert service.get_messages('42',transcribe_voice=False)['items'][1]['transcription_cached']
    assert len(calls)==1


def test_only_text_and_search_do_not_queue_any_voice(conversation):
    service,populate,_,calls,_,_=conversation
    populate(2)
    service.search_messages('something',chat_id='42')
    assert not calls and service._voice_integration is None
    result=service.get_messages('42',limit=1)
    assert result['items'][0]['text']=='Original Telegram text' and result['transcription_complete']
    assert not calls


def test_date_range_and_pagination_do_not_transcribe_outside_scope(conversation):
    service,populate,drain,calls,_,_=conversation
    populate(6);populate(2,cid='43')
    first=service.get_messages('42',limit=2,date_from=102,date_to=105)
    assert [i['message_id'] for i in first['items']]==['14','13']
    second=service.get_messages('42',limit=2,before_message_id=first['next_cursor'],date_from=102,date_to=105)
    assert [i['message_id'] for i in second['items']]==['12'] and second['next_cursor'] is None
    drain()
    assert len(calls)==3
    assert all(i['transcription_status']=='not_transcribed' for i in service.get_messages('43',transcribe_voice=False)['items'][1:])


def test_concurrent_reads_are_single_flight(conversation):
    service,populate,drain,calls,_,_=conversation
    populate(1)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _:service.get_messages('42'),range(20)))
    assert drain()['transcription_complete'] and len(calls)==1


def test_api_timeout_fails_one_voice_without_losing_text_or_other_voices(conversation):
    service,populate,drain,calls,_,_=conversation
    populate(2)
    manager=service.voice_integration()
    def provider(data,key):
        calls.append('attempt')
        if len(calls)==1:raise tx.TranscriptionError('provider_timeout_ambiguous')
        return 'Another message','en'
    manager.engine.provider=provider
    service.get_messages('42')
    result=drain()
    assert len(result['items'])==3 and result['items'][0]['text']=='Original Telegram text'
    assert {i['transcription_status'] for i in result['items'][1:]}=={'failed','completed'}
    service.get_messages('42');drain()
    assert len(calls)==2 and not result['transcription_complete']


def test_history_deadline_does_not_cancel_worker_and_single_tool_polls_same_job(conversation):
    service,populate,drain,calls,_,_=conversation
    populate(1);manager=service.voice_integration()
    entered=threading.Event();release=threading.Event()
    def provider(data,key):
        calls.append('attempt');entered.set();assert release.wait(5)
        return 'Finished later','en'
    manager.engine.provider=provider
    try:
        start=time.monotonic();result=service.get_messages('42')
        assert time.monotonic()-start<1 and not result['transcription_complete']
        assert entered.wait(2)
        assert manager.snapshot(result['items'][1])['transcription_status']=='processing'
    finally:release.set()
    assert drain()['items'][1]['text']=='Finished later'
    assert manager.single('personal','42','10')['replayed'] and len(calls)==1


def test_restart_preserves_cache_and_queued_jobs(conversation):
    service,populate,drain,calls,_,_=conversation
    populate(1);service.get_messages('42');drain()
    manager=service.voice_integration();manager.close()
    populate(2)
    item=service._adapter_factory('personal')._normalize_message(voice(11)).to_dict()
    with manager.store.connect() as c:
        now=time.time();c.execute("INSERT INTO voice_jobs VALUES ('personal','42','11',?,'queued',NULL,?,?,NULL)", (item['attachments'][0]['attachment_id'],now,now))
    service._voice_integration=ConversationVoice(service)
    result=drain()
    assert result['transcription_complete'] and len(calls)==2


def test_restart_of_uncertain_paid_job_never_rebills(conversation):
    service,populate,drain,calls,_,_=conversation
    populate(1);manager=service.voice_integration()
    manager.engine.provider=lambda *args:(_ for _ in ()).throw(tx.TranscriptionError('provider_timeout_ambiguous'))
    service.get_messages('42');drain();manager.close()
    with manager.store.connect() as c:c.execute("UPDATE voice_jobs SET status='processing',owner='previous-process'")
    service._voice_integration=ConversationVoice(service)
    result=drain()
    assert result['items'][1]['transcription_error']['code']=='request_already_reserved_no_rebill'
    assert not calls


@pytest.mark.parametrize('minutes',[20,30])
def test_long_original_ogg_is_processed_whole_with_duration_based_reservation(conversation,monkeypatch,minutes):
    service,populate,drain,calls,data,_=conversation
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_APPROVED_MAX_MICRO_USD','300000')
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_BUDGET_MICRO_USD','300000')
    data['audio']=audio(minutes*60*50)
    populate(1);service.get_messages('42')
    result=drain()
    assert result['transcription_complete'] and calls==[len(data['audio'])]
    with service.voice_integration().store.connect() as c:
        assert c.execute('SELECT reserved FROM transcriptions').fetchone()[0]==minutes*5000


def test_long_audio_over_poc_budget_is_visible_and_never_sent(conversation):
    service,populate,drain,calls,data,_=conversation
    data['audio']=audio(30*60*50)
    populate(1);service.get_messages('42')
    result=drain()
    assert result['items'][1]['transcription_error']['code']=='transcription_budget_exhausted'
    assert not calls and result['items'][0]['text']=='Original Telegram text'


def test_changed_source_audio_and_storage_errors_are_explicit(conversation):
    service,populate,drain,calls,_,_=conversation
    items=populate(1);service.get_messages('42');drain()
    attachment=replace(items[1].attachments[0],attachment_id='different-audio')
    items[1]=replace(items[1],attachments=(attachment,))
    assert service.get_messages('42')['items'][1]['transcription_error']['code']=='message_audio_changed'
    manager=service.voice_integration()
    manager.store.lookup=lambda *args:(_ for _ in ()).throw(sqlite3.OperationalError('private detail'))
    result=service.get_messages('42')
    assert result['items'][1]['transcription_error']['code']=='transcription_storage_unavailable'
    assert result['items'][0]['text']=='Original Telegram text' and len(calls)==1


def test_mcp_discovery_and_real_transport_unified_result(conversation,monkeypatch):
    service,populate,_,calls,_,_=conversation
    populate(2)
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_HISTORY_WAIT_SECONDS','2')
    async def run():
        async with Client(create_server(service)) as client:
            tools=(await client.list_tools()).tools
            history=next(t for t in tools if t.name=='telegram_get_messages')
            assert history.input_schema['properties']['transcribe_voice']['default'] is True
            assert {'date_from','date_to'}<=history.input_schema['properties'].keys()
            result=await client.call_tool('telegram_get_messages',{'chat_id':'42'})
            assert not result.is_error and result.structured_content['transcription_complete']
            assert result.structured_content['items'][1]['text']=='Синтетична мова. Тест.'
    asyncio.run(run())
    assert len(calls)==2


def test_legacy_cache_adoption_and_old_release_insert_remain_supported(conversation):
    service,populate,drain,calls,data,factory=conversation
    populate(1)
    manager=service.voice_integration()
    sha=verify_file(data['audio'],'voice.ogg','audio/ogg').sha256
    with manager.store.connect() as c:
        # Exact previous-release positional INSERT, including no source metadata.
        c.execute("INSERT INTO transcriptions VALUES ('personal','42','10',?,'completed',5000,'Legacy cache','en',?)", (sha,time.time()+86400))
    service.get_messages('42');result=drain()
    assert result['items'][1]['text']=='Legacy cache' and not calls
    with manager.store.connect() as c:
        assert len(c.execute('PRAGMA table_info(transcriptions)').fetchall())==9
        assert c.execute('SELECT audio_binding FROM transcription_metadata').fetchone()[0]
        assert c.execute('SELECT SUM(reserved) FROM transcriptions').fetchone()[0]==5000


@pytest.mark.parametrize('failure',['download','corrupt','size','configuration'])
def test_input_failures_remain_visible_without_paid_calls(conversation,monkeypatch,failure):
    from telegram_core.errors import TelegramOperationError
    service,populate,drain,calls,data,factory=conversation
    items=populate(1)
    if failure=='download':
        factory('personal').download_attachment=lambda *args:(_ for _ in ()).throw(TelegramOperationError('not found'))
    elif failure=='corrupt':data['audio']=b'not an ogg'
    elif failure=='size':
        items[1]=replace(items[1],attachments=(replace(items[1].attachments[0],size_bytes=20*1024*1024),))
    else:monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_CACHE_TTL_SECONDS','invalid')
    service.get_messages('42');result=drain()
    assert result['items'][1]['transcription_status']=='failed' and result['items'][1]['transcription_error']['code']
    assert not calls and result['items'][0]['text']=='Original Telegram text'


def test_completed_job_without_cache_is_terminal(conversation):
    service, populate, drain, calls, _, _ = conversation
    populate(1)
    service.get_messages("42")
    assert drain()["transcription_complete"]
    with service.voice_integration().store.connect() as connection:
        connection.execute("DELETE FROM transcription_metadata")
    result = service.get_messages("42", transcribe_voice=False)
    assert not result["transcription_complete"]
    assert result["transcription_pending_count"] == 0
    assert result["items"][1]["transcription_status"] == "failed"
    assert len(calls) == 1
