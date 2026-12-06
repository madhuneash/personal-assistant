/// This session's conversation, in memory only. Nothing is written to the phone: it is gone when the app
/// leaves the screen or closes.
library;

class ChatMessage {
  ChatMessage({required this.fromMe, required this.text});

  final bool fromMe;
  String text; // Assistant's reply grows while it streams in
}

class ChatHistory {
  ChatHistory({this.limit = 200});

  /// Oldest messages are dropped past this many, so a long session stays small.
  final int limit;

  final List<ChatMessage> messages = [];

  ChatMessage add({required bool fromMe, required String text}) {
    final m = ChatMessage(fromMe: fromMe, text: text);
    messages.add(m);
    if (messages.length > limit) messages.removeRange(0, messages.length - limit);
    return m;
  }

  void clear() => messages.clear();
}
