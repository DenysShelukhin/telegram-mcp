from __future__ import annotations
import asyncio
import json
import struct
import time

import pytest
from mcp import Client

from telegram_core.files import verify_file
from telegram_core.voice_audio import opus_duration, VoiceAudioError
from telegram_mcp import transcription as tx
from telegram_mcp.server import create_server
from telegram_mcp.service import TelegramService
from telegram_mcp.policy import PolicyDeniedError
from test_voice_search import make_adapter, voice, Result


def page(payloads, seq, flags=0, granule=0):
    assert all(len(p)<255 for p in payloads)
    raw=bytearray(b'OggS\x00'+bytes([flags])+struct.pack('<QII',granule,77,seq)+bytes(4)+bytes([len(payloads)]))
    raw+=bytes(map(len,payloads))+b''.join(payloads)
    crc=0
    for b in raw:
        crc ^= b<<24
        for _ in range(8): crc=((crc<<1)^(0x04c11db7 if crc&0x80000000 else 0))&0xffffffff
    struct.pack_into('<I',raw,22,crc)
    return bytes(raw)


def audio(n=2,eos=True):
    head=b'OpusHead'+bytes([1,1])+struct.pack('<HIhB',0,48000,0,0)
    data=page([head],0,2)+page([b'OpusTags'+bytes(8)],1)
    left=n; seq=2; total=0
    while left:
        count=min(left,255);left-=count;total+=count*960
        data+=page([b'\xf8\xff\xfe']*count,seq,4 if not left and eos else 0,total)
        seq+=1
    return data


@pytest.fixture
def configured(tmp_path,monkeypatch,make_adapter):
    key=tmp_path/'key';key.write_text('synthetic-test-key');key.chmod(0o600)
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_API_KEY_FILE',str(key))
    monkeypatch.setenv('TELEGRAM_TRANSCRIPTION_BUDGET_MICRO_USD','10000')
    monkeypatch.setenv('TELEGRAM_MCP_STATE_ROOT',str(tmp_path))
    data=audio()
    adapters={};lifecycle=[]
    def factory(account):
        if account not in adapters:
            a=make_adapter(account=account)
            a.start=lambda:lifecycle.append('start')
            a.close=lambda:lifecycle.append('close')
            a._client.call_method=lambda method,params:Result(voice(int(params['message_id']),int(params['chat_id'])))
            a.download_attachment=lambda *args:(verify_file(data,'voice.ogg','audio/ogg'),data)
            adapters[account]=a
        return adapters[account]
    calls=[]
    def provider(data,key):
        assert lifecycle[-1]=='close'
        calls.append((len(data),key))
        return 'Привіт. Проверка речи.', 'uk'
    service=TelegramService(factory)
    instance=tx.TranscriptionService(service,store_path=tmp_path/'store.sqlite',provider=provider)
    yield instance,service,calls,factory,data
    if instance.store: instance.store.close()


def test_ogg_packet_duration_and_checks():
    assert opus_duration(audio())==.04
    assert opus_duration(audio(eos=False))==.04  # Observed Telegram EOF on full page.
    with pytest.raises(VoiceAudioError,match='duration'): opus_duration(audio(3001))
    for data in [b'',b'not audio',audio()[:-1],audio()+b'garbage',audio()+audio()]:
        with pytest.raises(VoiceAudioError):opus_duration(data)
    bad=bytearray(audio());bad[-1]^=1
    with pytest.raises(VoiceAudioError,match='checksum'):opus_duration(bytes(bad))


def test_actual_text_repeat_and_restart(configured):
    instance,service,calls,_,_=configured
    first=instance.transcribe('personal','42','10')
    second=instance.transcribe('personal','42','10')
    assert first['processing_status']=='completed' and first['transcript']=='Привіт. Проверка речи.'
    assert first['detected_language']=='uk' and first['reserved_micro_usd']==5000
    assert second['transcript']==first['transcript'] and second['replayed'] and second['reserved_micro_usd']==0
    fresh=tx.TranscriptionService(service,store_path=instance.store_path,provider=instance.provider)
    assert fresh.transcribe('personal','42','10')['replayed'] and len(calls)==1
    fresh.store.close()


def test_account_partition_and_global_budget(configured):
    instance,_,calls,_,_=configured
    assert instance.transcribe('personal','42','10')['processing_status']=='completed'
    other=instance.transcribe('test','42','10')
    assert not other['replayed'] and other['account']=='test'
    result=instance.transcribe('personal','42','11')
    assert result['structured_error']['code']=='transcription_budget_exhausted' and len(calls)==2
    with pytest.raises(PolicyDeniedError): instance.transcribe('unknown','42','10')


def test_timeout_is_never_automatically_rebilled(configured):
    instance,_,calls,_,_=configured
    def failing(data,key):
        calls.append('attempt');raise tx.TranscriptionError('provider_timeout_ambiguous')
    instance.provider=failing
    first=instance.transcribe('personal','42','10')
    again=instance.transcribe('personal','42','10')
    assert first['structured_error']['code']=='provider_timeout_ambiguous'
    assert again['structured_error']['code']=='request_already_reserved_no_rebill' and len(calls)==1


def test_cache_expiry_scrubs_text_but_keeps_billing_tombstone(configured):
    instance,_,calls,_,_=configured
    instance.transcribe('personal','42','10')
    with instance.store.connect() as c:c.execute('UPDATE transcriptions SET expires=?',(time.time()-1,))
    result=instance.transcribe('personal','42','10')
    assert result['structured_error']['code']=='cache_expired_no_rebill' and len(calls)==1
    with instance.store.connect() as c:assert c.execute('SELECT transcript FROM transcriptions').fetchone()[0] is None


@pytest.mark.parametrize('chat,message',[('0','10'),('42','-1'),('wrong','10'),('42','1.0')])
def test_bad_identifiers(configured,chat,message):
    i,_,calls,_,_=configured
    assert i.transcribe('personal',chat,message)['processing_status']=='failed'
    assert not calls


def test_disabled_is_no_paid_or_telegram_work(configured,monkeypatch):
    i,_,calls,factory,_=configured
    monkeypatch.delenv('TELEGRAM_TRANSCRIPTION_API_KEY_FILE')
    assert i.transcribe('personal','42','10')['structured_error']['code']=='transcription_not_configured'
    assert not calls


def test_binding_content_and_audio_changes(configured):
    i,_,calls,factory,data=configured
    a=factory('personal');original=a._client.call_method
    a._client.call_method=lambda *args,**kwargs:Result(voice(cid=43))
    assert i.transcribe('personal','42','10')['structured_error']['code']=='voice_message_binding_mismatch'
    a._client.call_method=lambda *args,**kwargs:Result({**voice(),'content':{'@type':'messageText'}})
    assert i.transcribe('personal','42','10')['structured_error']['code']=='message_is_not_voice_note'
    a._client.call_method=original
    assert i.transcribe('personal','42','10')['processing_status']=='completed'
    changed=audio(3)
    a.download_attachment=lambda *args:(verify_file(changed,'voice.ogg','audio/ogg'),changed)
    assert i.transcribe('personal','42','10')['structured_error']['code']=='message_audio_changed'
    assert len(calls)==1


def test_mcp_returns_unicode_transcript_not_a_handle(configured,monkeypatch):
    instance,service,calls,_,_=configured
    monkeypatch.setattr(tx,'openai_transcribe',instance.provider)
    async def run():
        async with Client(create_server(service)) as c:
            r=await c.call_tool('telegram_transcribe_voice',{'chat_id':'42','message_id':'10'})
            assert not r.is_error and r.structured_content['transcript']=='Привіт. Проверка речи.'
            assert r.structured_content['processing_status']=='completed'
    asyncio.run(run())


@pytest.mark.parametrize('status,expected',[(200,None),(401,'provider_auth_failed'),(429,'provider_rate_or_quota_limit'),(302,'provider_http_error')])
def test_openai_protocol_and_secret_redaction(monkeypatch,caplog,status,expected):
    calls=[]
    class Response:
        def __init__(self):self.status=status;self.data=json.dumps({'text':'Синтетичний текст','languages':[{'code':'uk'}]}).encode()
        def read1(self,n):part=self.data[:n];self.data=self.data[n:];return part
    class Conn:
        sock=None
        def __init__(self,host,port,**kwargs):assert host=='api.openai.com' and port==443
        def request(self,method,path,body,headers):
            assert method=='POST' and path=='/v1/audio/transcriptions'
            assert headers['Authorization']=='Bearer private-key'
            assert b'Content-Type: audio/ogg' in body and tx.MODEL.encode() in body
            calls.append('request')
        def getresponse(self):return Response()
        def close(self):calls.append('close')
    monkeypatch.setattr(tx.http.client,'HTTPSConnection',Conn)
    if expected:
        with pytest.raises(tx.TranscriptionError,match=expected):tx.openai_transcribe(audio(),'private-key')
    else:assert tx.openai_transcribe(audio(),'private-key')==('Синтетичний текст','uk')
    assert calls==['request','close'] and 'private-key' not in caplog.text and 'Синтетичний' not in caplog.text


def test_reservation_budget_is_atomic_across_concurrent_workers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store=tx.TranscriptStore(tmp_path/'budget.sqlite',janitor=False)
    def reserve(index):
        try:
            store.reserve('personal','42',str(index),'synthetic-sha',10000)
            return True
        except tx.TranscriptionError as e:
            assert e.code=='transcription_budget_exhausted'
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve,range(20)))==2
    with store.connect() as c:
        assert c.execute('SELECT SUM(reserved) FROM transcriptions').fetchone()[0]==10000
    store.close()


def test_empty_provider_output_not_claimed_as_success_or_retried(configured):
    i,_,calls,_,_=configured
    def empty(data,key):calls.append('empty');return '',None
    i.provider=empty
    assert i.transcribe('personal','42','10')['structured_error']['code']=='provider_empty_or_invalid_transcript'
    assert i.transcribe('personal','42','10')['structured_error']['code']=='request_already_reserved_no_rebill'
    assert len(calls)==1


def test_world_readable_key_is_rejected_without_paid_work(configured,monkeypatch):
    import os
    from pathlib import Path
    i,_,calls,_,_=configured
    Path(os.environ['TELEGRAM_TRANSCRIPTION_API_KEY_FILE']).chmod(0o644)
    result=i.transcribe('personal','42','10')
    assert result['structured_error']['code']=='transcription_key_permissions_invalid' and not calls
