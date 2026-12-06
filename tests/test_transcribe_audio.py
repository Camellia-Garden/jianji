import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from faster_whisper.audio import decode_audio

from engine.transcribe import transcribe


class TranscribeAudioTests(unittest.TestCase):
    def test_subtitles_work_when_pyav_rejects_metadata_errors(self):
        samples = np.array([-32768, -16384, 0, 16384, 32767], dtype='<i2')
        received = []

        def extract_audio(command):
            with wave.open(str(command[-1]), 'wb') as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(samples.tobytes())

        def recognize(audio, **kwargs):
            # WhisperModel also decodes paths through PyAV, but accepts arrays directly.
            if not isinstance(audio, np.ndarray):
                audio = decode_audio(audio)
            received.append(audio)
            word = SimpleNamespace(word='字幕', start=0, end=.0002, probability=.9)
            segment = SimpleNamespace(text='字幕', end=.0002, words=[word])
            return iter([segment]), SimpleNamespace(language='zh', duration=.5003125)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / '中文素材.mp4'
            source.write_bytes(b'source')
            (root / 'model.bin').touch()
            with patch('engine.transcribe._resolve_model', return_value=str(root)), \
                 patch('engine.transcribe.ff.probe', return_value={'duration_us': 312}), \
                 patch('engine.transcribe.ff.run', side_effect=extract_audio), \
                 patch('engine.transcribe._load_model', return_value=SimpleNamespace(transcribe=recognize)), \
                 patch('av.open', side_effect=TypeError("open() got an unexpected keyword argument 'metadata_errors'")) as av_open:
                cues = transcribe(str(source), cache_dir=root / 'cache')
                self.assertEqual(cues[0].text, '字幕')
                self.assertEqual((cues[0].start_us, cues[0].end_us), (0, 200))
                self.assertEqual(received[0].dtype, np.float32)
                np.testing.assert_array_equal(received[0], samples.astype(np.float32) / 32768.0)
                av_open.assert_not_called()
                self.assertEqual(transcribe(str(source), cache_dir=root / 'cache'), cues)
                self.assertEqual(len(received), 1)


if __name__ == '__main__':
    unittest.main()
