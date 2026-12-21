import 'dart:async';
import 'dart:math';

import 'package:audio_service/audio_service.dart';
import 'package:audio_session/audio_session.dart';
import 'package:flutter/foundation.dart';
import 'package:just_audio/just_audio.dart';

import '../models/song.dart';
import 'drive_service.dart';

/// Kết nối trực tiếp `AudioPlayer` (just_audio 0.10.6) với thanh điều khiển
/// thông báo & màn hình khóa Android (`audio_service 0.18.19`), không qua
/// `just_audio_background` để tránh xung đột `JustAudioPlatform`.
class ApexAudioHandler extends BaseAudioHandler with SeekHandler {
  final MusicPlayerController controller;

  ApexAudioHandler(this.controller) {
    controller.player.playbackEventStream
        .map(_transformEvent)
        .pipe(playbackState);
  }

  void updateNowPlaying(Song song, Duration? duration) {
    mediaItem.add(
      MediaItem(
        id: song.driveFileId,
        album: 'BKApexMusic',
        title: song.title,
        artist: song.displayArtist,
        duration: duration,
        artUri: song.thumbnailUrl != null && song.thumbnailUrl!.isNotEmpty
            ? Uri.tryParse(song.thumbnailUrl!)
            : null,
      ),
    );
  }

  @override
  Future<void> play() => controller.player.play();

  @override
  Future<void> pause() => controller.player.pause();

  @override
  Future<void> seek(Duration position) => controller.player.seek(position);

  @override
  Future<void> stop() => controller.player.stop();

  @override
  Future<void> skipToNext() => controller.playNext();

  @override
  Future<void> skipToPrevious() => controller.playPrevious();

  PlaybackState _transformEvent(PlaybackEvent event) {
    final p = controller.player;
    return PlaybackState(
      controls: [
        MediaControl.skipToPrevious,
        if (p.playing) MediaControl.pause else MediaControl.play,
        MediaControl.skipToNext,
      ],
      systemActions: const {
        MediaAction.seek,
        MediaAction.seekForward,
        MediaAction.seekBackward,
      },
      androidCompactActionIndices: const [0, 1, 2],
      processingState: const {
        ProcessingState.idle: AudioProcessingState.idle,
        ProcessingState.loading: AudioProcessingState.loading,
        ProcessingState.buffering: AudioProcessingState.buffering,
        ProcessingState.ready: AudioProcessingState.ready,
        ProcessingState.completed: AudioProcessingState.completed,
      }[p.processingState]!,
      playing: p.playing,
      updatePosition: p.position,
      bufferedPosition: p.bufferedPosition,
      speed: p.speed,
      queueIndex: event.currentIndex,
    );
  }
}

class MusicPlayerController extends ChangeNotifier {
  final DriveService drive;
  final AudioPlayer player = AudioPlayer();
  ApexAudioHandler? _audioHandler;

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
    _initAudioSystem();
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
    } catch (e) {
      debugPrint('AudioSession configure error: $e');
    }
    try {
      _audioHandler = await AudioService.init(
        builder: () => ApexAudioHandler(this),
        config: const AudioServiceConfig(
          androidNotificationChannelId: 'com.dutvcore.bkapexmusic.channel.audio',
          androidNotificationChannelName: 'BKApexMusic Playback',
          androidNotificationOngoing: false,
          androidStopForegroundOnPause: true,
        ),
      );
    } catch (e) {
      debugPrint('AudioService init skipped (direct playback still active): $e');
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
      Duration? dur;
      final cached = await drive.cachedFileFor(song.driveFileId);
      if (await cached.exists() && await cached.length() > 1024) {
        try {
          dur = await player.setFilePath(cached.path);
        } catch (cacheErr) {
          debugPrint('Cached file corrupted, falling back to Drive stream: $cacheErr');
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
      _audioHandler?.updateNowPlaying(song, dur ?? player.duration);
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
    notifyListeners();
  }

  Future<void> playNext() async {
    if (queue.isEmpty) return;
    if (isShuffle && queue.length > 1) {
      final next = queue[_random.nextInt(queue.length)];
      await playSong(next);
      return;
    }
    final idx = queue.indexWhere((s) => s.driveFileId == currentSong?.driveFileId);
    final nextIdx = idx < 0 ? 0 : (idx + 1) % queue.length;
    await playSong(queue[nextIdx]);
  }

  Future<void> playPrevious() async {
    if (queue.isEmpty) return;
    if (player.position.inSeconds > 3) {
      await player.seek(Duration.zero);
      return;
    }
    final idx = queue.indexWhere((s) => s.driveFileId == currentSong?.driveFileId);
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
    player.dispose();
    super.dispose();
  }
}
