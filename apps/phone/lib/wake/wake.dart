/// On-phone "hello assistant" wake word. Copy `lib/wake/` and `assets/wake/` (from
/// `scripts/fetch-phone-wake-model.sh`) into another Flutter app to reuse it; it needs `sherpa_onnx` and
/// `path_provider`, and the assets listed in pubspec.yaml.
library;

export 'wake_detector.dart';
export 'wake_match.dart';
