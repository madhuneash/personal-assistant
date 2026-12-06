/// One microphone setup for everything the PC hears: talking, enrolling a voice and the wake word.
///
/// Android's speech-recognition source: tuned for speech, without the call processing that colours a voice, so
/// the voice check hears you the same way each time (and the same way it heard you when you taught it).
library;

import 'package:record/record.dart';

const micConfig = RecordConfig(
  encoder: AudioEncoder.pcm16bits,
  sampleRate: 16000,
  numChannels: 1,
  androidConfig: AndroidRecordConfig(audioSource: AndroidAudioSource.voiceRecognition),
);
