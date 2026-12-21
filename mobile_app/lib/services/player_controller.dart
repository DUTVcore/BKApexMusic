import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:just_audio/just_audio.dart';

import '../models/song.dart';
import 'drive_service.dart';

class MusicPlayerController extends ChangeNotifier {
  final DriveService drive;
  final AudioPlayer player = AudioPlayer();

  List<Song> queue = <Song>[];
  Song? currentSong;
  bool isShuffle = false;
  bool isRepeat = false;
  bool isLoadingTrack = false;
  String? errorMessage;

  final Random _random = Random();

  MusicPlayerController(this.drive) {
    player.playerStateStream.listen((state) {
      if (state.processingState == ProcessingState.completed) {
        if (isRepeat) {
          player.seek(Duration.zero);
          player.play();
        } else {
          playNext();
        }
      }
      notifyListeners();
    });
  }

  bool get isPlaying => player.playing;

  Future<void> playSong(Song song, {List<Song>? fromQueue}) async {
    if (fromQueue != null) {
      queue = List<Song>.from(fromQueue);
    }
    currentSong = song;
    isLoadingTrack = true;
    errorMessage = null;
    notifyListeners();

    try {
      final cached = await drive.cachedFileFor(song.driveFileId);
      if (await cached.exists() && await cached.length() > 0) {
        await player.setFilePath(cached.path);
      } else {
        final headers = await drive.authHeaders();
        await player.setAudioSource(
          AudioSource.uri(drive.mediaUri(song.driveFileId), headers: headers),
        );
      }
      await player.play();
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
      await player.play();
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
    player.dispose();
    super.dispose();
  }
}
