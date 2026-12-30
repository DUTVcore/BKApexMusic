import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:audio_service/audio_service.dart';
import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:just_audio/just_audio.dart';
import 'package:path_provider/path_provider.dart';

import '../models/song.dart';
import 'drive_service.dart';

/// Kết nối trực tiếp `AudioPlayer` (just_audio) với thanh điều khiển thông báo,
/// màn hình khóa & Dynamic Island Android (`audio_service`), đồng bộ đầy đủ cả
/// `playbackEventStream`, `playerStateStream` (Play/Pause) và `durationStream`.
class ApexAudioHandler extends BaseAudioHandler with SeekHandler {
  final MusicPlayerController controller;
  final List<StreamSubscription<dynamic>> _subs = <StreamSubscription<dynamic>>[];

  ApexAudioHandler(this.controller) {
    final p = controller.player;
    _subs.add(p.playbackEventStream.listen((_) => broadcastCurrentState()));
    // Quan trọng: playbackEventStream không bắn khi đổi trạng thái Play/Pause,
    // phải nghe thêm playerStateStream để Android MediaSession hiện popup ngay!
    _subs.add(p.playerStateStream.listen((_) => broadcastCurrentState()));
    _subs.add(p.positionDiscontinuityStream.listen((_) => broadcastCurrentState()));
    _subs.add(
      p.durationStream.listen((dur) {
        final item = mediaItem.value;
        if (dur != null && item != null && item.duration != dur) {
          mediaItem.add(item.copyWith(duration: dur));
        }
      }),
    );
  }

  void updateNowPlaying(Song song, Duration? duration, {Uri? fallbackArtUri}) {
    final remoteArt = song.thumbnailUrl != null && song.thumbnailUrl!.isNotEmpty
        ? Uri.tryParse(song.thumbnailUrl!)
        : null;
    mediaItem.add(
      MediaItem(
        id: song.driveFileId,
        album: 'BKApexMusic',
        title: song.title,
        artist: song.displayArtist,
        duration: duration,
        artUri: remoteArt ?? fallbackArtUri,
      ),
    );
    broadcastCurrentState();
  }

  void broadcastCurrentState() {
    final p = controller.player;
    final playing = p.playing;
    playbackState.add(
      PlaybackState(
        controls: [
          MediaControl.skipToPrevious,
          if (playing) MediaControl.pause else MediaControl.play,
          MediaControl.skipToNext,
        ],
        systemActions: const {
          MediaAction.seek,
          MediaAction.seekForward,
          MediaAction.seekBackward,
          MediaAction.playPause,
        },
        androidCompactActionIndices: const [0, 1, 2],
        processingState: const {
          ProcessingState.idle: AudioProcessingState.idle,
          ProcessingState.loading: AudioProcessingState.loading,
          ProcessingState.buffering: AudioProcessingState.buffering,
          ProcessingState.ready: AudioProcessingState.ready,
          ProcessingState.completed: AudioProcessingState.completed,
        }[p.processingState]!,
        playing: playing,
        updatePosition: p.position,
        bufferedPosition: p.bufferedPosition,
        speed: p.speed,
        queueIndex: p.currentIndex ?? 0,
      ),
    );
  }

  @override
  Future<void> play() async {
    unawaited(controller.player.play());
    broadcastCurrentState();
  }

  @override
  Future<void> pause() async {
    await controller.player.pause();
    broadcastCurrentState();
  }

  @override
  Future<void> seek(Duration position) async {
    await controller.player.seek(position);
    broadcastCurrentState();
  }

  @override
  Future<void> stop() async {
    await controller.player.stop();
    broadcastCurrentState();
    await super.stop();
  }

  @override
  Future<void> skipToNext() => controller.playNext();

  @override
  Future<void> skipToPrevious() => controller.playPrevious();

  Future<void> disposeHandler() async {
    for (final s in _subs) {
      await s.cancel();
    }
    _subs.clear();
  }
}

class MusicPlayerController extends ChangeNotifier {
  static const _externalAudioMethod = MethodChannel(
    'com.dutvcore.bkapexmusic/external_audio',
  );
  static const _externalAudioEvents = EventChannel(
    'com.dutvcore.bkapexmusic/external_audio_stream',
  );

  final DriveService drive;
  final AudioPlayer player = AudioPlayer();
  ApexAudioHandler? _audioHandler;
  Uri? _defaultArtUri;
  late final Future<void> _audioReady;
  StreamSubscription<dynamic>? _externalAudioSub;

  List<Song> queue = <Song>[];
  Song? currentSong;
  bool isShuffle = false;
  bool isRepeat = false;
  bool isLoadingTrack = false;
  String? errorMessage;

  // Sleep timer
  Timer? _sleepTimer;
  DateTime? sleepEndTime;
  bool stopAfterCurrentTrack = false;

  final Random _random = Random();

  MusicPlayerController(this.drive) {
    _audioReady = _initAudioSystem();
    _initExternalAudioListener();
    player.playerStateStream.listen((state) {
      if (state.processingState == ProcessingState.completed) {
        if (stopAfterCurrentTrack) {
          stopAfterCurrentTrack = false;
          player.pause();
          player.seek(Duration.zero);
        } else if (isRepeat) {
          player.seek(Duration.zero);
          player.play();
        } else {
          playNext();
        }
      }
      notifyListeners();
    });
  }

  Future<void> _initAudioSystem() async {
    try {
      final session = await AudioSession.instance;
      await session.configure(const AudioSessionConfiguration.music());
      session.becomingNoisyEventStream.listen((_) => player.pause());
    } catch (e) {
      debugPrint('AudioSession configure error: $e');
    }
    try {
      final bytes = await rootBundle.load('assets/logo.png');
      final dir = await getTemporaryDirectory();
      final artFile = File('${dir.path}/bkapex_logo_art_v1.png');
      if (!await artFile.exists()) {
        await artFile.writeAsBytes(bytes.buffer.asUint8List(), flush: true);
      }
      _defaultArtUri = Uri.file(artFile.path);
    } catch (_) {}
    try {
      _audioHandler = await AudioService.init(
        builder: () => ApexAudioHandler(this),
        config: const AudioServiceConfig(
          androidNotificationChannelId: 'com.dutvcore.bkapexmusic.channel.audio',
          androidNotificationChannelName: 'BKApexMusic Playback',
          androidNotificationChannelDescription:
              'Điều khiển phát nhạc nền & màn hình khóa BKApexMusic',
          notificationColor: Color(0xFFE11D48),
          // Giữ foreground media notification khi pause giống SoundCloud/Spotify
          // và tránh lỗi ForegroundServiceStartNotAllowedException trên Android 12+
          androidNotificationOngoing: false,
          androidStopForegroundOnPause: false,
        ),
      );
    } catch (e) {
      debugPrint('AudioService init skipped (direct playback still active): $e');
    }
  }

  void _initExternalAudioListener() {
    try {
      _externalAudioSub = _externalAudioEvents
          .receiveBroadcastStream()
          .listen((event) {
        if (event is Map) {
          final path = event['path']?.toString();
          final title = event['title']?.toString();
          if (path != null && path.isNotEmpty) {
            unawaited(playExternalLocalFile(path, title: title));
          }
        }
      }, onError: (_) {});

      unawaited(
        _externalAudioMethod
            .invokeMapMethod<String, dynamic>('getInitialAudioFile')
            .then((data) {
          if (data != null) {
            final path = data['path']?.toString();
            final title = data['title']?.toString();
            if (path != null && path.isNotEmpty) {
              unawaited(playExternalLocalFile(path, title: title));
            }
          }
        }).catchError((_) {}),
      );
    } catch (_) {
      // Bỏ qua trong môi trường widget test hoặc nền tảng không có kênh native
    }
  }

  /// Phát file nhạc được mở từ trình quản lý file khi đặt BKApexMusic làm app Nhạc mặc định.
  Future<void> playExternalLocalFile(String filePath, {String? title}) async {
    final cleanTitle = (title != null && title.trim().isNotEmpty)
        ? title.trim().replaceAll(RegExp(r'\.[a-zA-Z0-9]{2,4}$'), '')
        : 'Tệp âm thanh';
    final localSong = Song(
      id: 'local:$filePath',
      title: cleanTitle,
      artist: 'Thiết bị của bạn',
      source: 'local',
      driveFileId: 'local:$filePath',
      fileName: title ?? cleanTitle,
    );

    currentSong = localSong;
    if (!queue.any((s) => s.driveFileId == localSong.driveFileId)) {
      queue = <Song>[localSong, ...queue];
    }
    isLoadingTrack = true;
    errorMessage = null;
    notifyListeners();

    try {
      await _audioReady;
      final dur = await player.setFilePath(filePath);
      _audioHandler?.updateNowPlaying(
        localSong,
        dur ?? player.duration,
        fallbackArtUri: _defaultArtUri,
      );
      unawaited(player.play());
    } catch (e) {
      errorMessage = 'Không mở được tệp nhạc: $e';
    } finally {
      isLoadingTrack = false;
      notifyListeners();
    }
  }

  bool get isPlaying => player.playing;

  String? get sleepLabel {
    if (stopAfterCurrentTrack) return 'Hết bài';
    if (sleepEndTime == null) return null;
    final rem = sleepEndTime!.difference(DateTime.now());
    if (rem.isNegative) return null;
    final mins = rem.inMinutes + 1;
    return '${mins}p';
  }

  void setSleepMinutes(int? minutes, {bool endOfTrack = false}) {
    _sleepTimer?.cancel();
    _sleepTimer = null;
    sleepEndTime = null;
    stopAfterCurrentTrack = endOfTrack;
    if (minutes != null && minutes > 0) {
      sleepEndTime = DateTime.now().add(Duration(minutes: minutes));
      _sleepTimer = Timer(Duration(minutes: minutes), () {
        sleepEndTime = null;
        player.pause();
        notifyListeners();
      });
    }
    notifyListeners();
  }

  Future<void> playSong(Song song, {List<Song>? fromQueue}) async {
    if (fromQueue != null) {
      queue = List<Song>.from(fromQueue);
    }
    currentSong = song;
    isLoadingTrack = true;
    errorMessage = null;
    notifyListeners();

    try {
      await _audioReady;
      Duration? dur;
      if (song.driveFileId.startsWith('local:')) {
        final localPath = song.driveFileId.substring('local:'.length);
        dur = await player.setFilePath(localPath);
      } else {
        final cached = await drive.cachedFileFor(song.driveFileId);
        if (await cached.exists() && await cached.length() > 1024) {
          try {
            dur = await player.setFilePath(cached.path);
          } catch (cacheErr) {
            debugPrint(
              'Cached file corrupted, falling back to Drive stream: $cacheErr',
            );
            await cached.delete();
            final headers = await drive.authHeaders();
            dur = await player.setAudioSource(
              AudioSource.uri(drive.mediaUri(song.driveFileId), headers: headers),
            );
          }
        } else {
          final headers = await drive.authHeaders();
          dur = await player.setAudioSource(
            AudioSource.uri(drive.mediaUri(song.driveFileId), headers: headers),
          );
        }
      }
      _audioHandler?.updateNowPlaying(
        song,
        dur ?? player.duration,
        fallbackArtUri: _defaultArtUri,
      );
      // Không await player.play() vô hạn vì just_audio trả Future khi bài dừng/hết
      unawaited(player.play());
    } catch (e) {
      errorMessage = 'Không phát được bài này: $e';
    } finally {
      isLoadingTrack = false;
      notifyListeners();
    }
  }

  Future<void> togglePlayPause() async {
    if (currentSong == null) {
      if (queue.isNotEmpty) await playSong(queue.first);
      return;
    }
    if (player.playing) {
      await player.pause();
    } else {
      unawaited(player.play());
    }
    _audioHandler?.broadcastCurrentState();
    notifyListeners();
  }

  Future<void> playNext() async {
    if (queue.isEmpty) return;
    if (isShuffle && queue.length > 1) {
      final next = queue[_random.nextInt(queue.length)];
      await playSong(next);
      return;
    }
    final idx = queue.indexWhere(
      (s) => s.driveFileId == currentSong?.driveFileId,
    );
    final nextIdx = idx < 0 ? 0 : (idx + 1) % queue.length;
    await playSong(queue[nextIdx]);
  }

  Future<void> playPrevious() async {
    if (queue.isEmpty) return;
    if (player.position.inSeconds > 3) {
      await player.seek(Duration.zero);
      return;
    }
    final idx = queue.indexWhere(
      (s) => s.driveFileId == currentSong?.driveFileId,
    );
    final prevIdx = idx <= 0 ? queue.length - 1 : idx - 1;
    await playSong(queue[prevIdx]);
  }

  void toggleShuffle() {
    isShuffle = !isShuffle;
    notifyListeners();
  }

  void toggleRepeat() {
    isRepeat = !isRepeat;
    notifyListeners();
  }

  @override
  void dispose() {
    _sleepTimer?.cancel();
    _externalAudioSub?.cancel();
    _audioHandler?.disposeHandler();
    player.dispose();
    super.dispose();
  }
}
