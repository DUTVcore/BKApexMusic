import 'package:flutter_test/flutter_test.dart';

import 'package:bkapexmusic/main.dart';

void main() {
  testWidgets('BKApexMusicApp renders smoke test', (WidgetTester tester) async {
    await tester.pumpWidget(const BKApexMusicApp());
    expect(find.byType(BKApexMusicApp), findsOneWidget);
  });
}
