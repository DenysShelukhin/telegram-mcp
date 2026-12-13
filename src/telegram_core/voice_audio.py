"""Bounded Ogg/Opus structural and duration validation; not a speech decoder."""
from __future__ import annotations
import struct


class VoiceAudioError(ValueError):
    pass


def opus_duration(data: bytes, *, maximum_seconds: int = 60) -> float:
    """Check a single Ogg/Opus stream ending on a complete packet/page, CRC and packet duration bound.

    Count packet TOC durations rather than trusting sender metadata/granules for
    the paid-request ceiling. Decoding is performed by the transcription provider.
    """
    offset = sequence = samples = packet_index = 0
    serial = None
    packet = bytearray()
    eos = False
    while offset < len(data):
        if eos or offset + 27 > len(data) or data[offset:offset+4] != b'OggS' or data[offset+4] != 0:
            raise VoiceAudioError('invalid_ogg_stream')
        flags = data[offset+5]
        if flags & ~7 or bool(flags & 1) != bool(packet):
            raise VoiceAudioError('invalid_ogg_continuation')
        sid, seq, crc = struct.unpack_from('<III', data, offset+14)
        if serial is None:
            if not flags & 2 or seq != 0:
                raise VoiceAudioError('invalid_ogg_start')
            serial = sid
        elif flags & 2:
            raise VoiceAudioError('unsupported_chained_ogg')
        if sid != serial or seq != sequence:
            raise VoiceAudioError('invalid_ogg_sequence')
        sequence += 1
        count = data[offset+26]
        header_end = offset + 27 + count
        if header_end > len(data):
            raise VoiceAudioError('invalid_ogg_page')
        lacing = data[offset+27:header_end]
        end = header_end + sum(lacing)
        if end > len(data):
            raise VoiceAudioError('invalid_ogg_page')
        page = bytearray(data[offset:end])
        page[22:26] = b'\x00'*4
        calculated = 0
        for byte in page:
            calculated ^= byte << 24
            for _ in range(8):
                calculated = ((calculated << 1) ^ (0x04c11db7 if calculated & 0x80000000 else 0)) & 0xffffffff
        if calculated != crc:
            raise VoiceAudioError('invalid_ogg_checksum')
        pos = header_end
        for length in lacing:
            packet.extend(data[pos:pos+length]); pos += length
            if length == 255:
                continue
            if packet_index == 0:
                if len(packet) < 19 or packet[:8] != b'OpusHead' or packet[8] > 15 or packet[9] not in (1, 2):
                    raise VoiceAudioError('unsupported_audio_codec')
            elif packet_index == 1:
                if packet[:8] != b'OpusTags':
                    raise VoiceAudioError('invalid_opus_tags')
            else:
                if not packet:
                    raise VoiceAudioError('invalid_opus_packet')
                config, framing = packet[0] >> 3, packet[0] & 3
                frame = ((480, 960, 1920, 2880)[config & 3] if config < 12 else
                         (480, 960)[config & 1] if config < 16 else (120, 240, 480, 960)[config & 3])
                if framing == 3 and len(packet) < 2:
                    raise VoiceAudioError('invalid_opus_packet')
                frames = 1 if framing == 0 else 2 if framing in (1, 2) else packet[1] & 63
                if frames == 0 or frames * frame > 5760:
                    raise VoiceAudioError('invalid_opus_packet')
                samples += frames * frame
                if samples > maximum_seconds * 48000:
                    raise VoiceAudioError('voice_duration_limit')
            packet_index += 1
            packet.clear()
        eos = bool(flags & 4)
        offset = end
    if packet or packet_index < 3 or samples == 0:
        raise VoiceAudioError('incomplete_ogg_stream')
    return samples / 48000
