# BKApexMusic

**BKApexMusic** is a personal music streaming project that uses Google Drive as the music storage layer and a Python backend to access, index, and serve music data.

The project is currently in the early MVP stage. At this point, the main focus is building the core connection between the backend and Google Drive, then gradually expanding it into a complete personal music streaming application.

---

## Overview

The main idea of BKApexMusic is to build a private music streaming system where music files are stored on Google Drive, while the backend handles file indexing, metadata processing, and streaming preparation.

Basic architecture:

```txt
Google Drive
    ↓
Python Backend
    ↓
API / Metadata / Stream URL
    ↓
Mobile App / Frontend
```

Google Drive acts as the private storage for music files such as `.mp3` and `.wav`.  
The backend connects to Google Drive through the Google Drive API, scans the music folder, and prepares the data for the frontend or mobile app.

---

## Current Status

The project is still under development.

Currently implemented:

- Connected Python backend to Google Drive API.
- Used a Google Cloud Service Account for authentication.
- Scanned a private Google Drive folder.
- Listed music files from the folder.
- Retrieved basic file information such as file name and file ID.
- Created a simple test script to verify the connection.

Example output:

```txt
Connecting to Google Drive...

=> Music files found:
- Song Name.mp3 (ID: ...)
- Another Song.mp3 (ID: ...)
```

---

## Project Goals

The main goals of this project are:

- Build a private personal music streaming system.
- Store music files securely on Google Drive.
- Create a Python backend to manage music data.
- Provide APIs for a future mobile or frontend application.
- Support music playback through temporary stream URLs.
- Add caching and offline playback in later stages.

---

## Tech Stack

Current stack:

- Python
- Google Drive API
- Google Cloud Service Account

Planned stack:

- FastAPI for backend API development
- React Native for the mobile application
- `react-native-track-player` for music playback
- Local cache/offline storage for better user experience

---

## Planned Features

### Backend

- [x] Connect to Google Drive API
- [x] Scan music files from a Drive folder
- [x] Retrieve file names and file IDs
- [ ] Build a FastAPI backend
- [ ] Create an endpoint to return the music list
- [ ] Create an endpoint to stream music files
- [ ] Extract metadata such as artist, title, album, and cover image
- [ ] Generate temporary stream URLs

### Mobile App / Frontend

- [ ] Display music list
- [ ] Create a music player screen
- [ ] Add play, pause, next, and previous controls
- [ ] Support playlist creation
- [ ] Support background playback
- [ ] Connect the app to the backend API

### Optimization

- [ ] Add local caching
- [ ] Add offline playback
- [ ] Improve loading speed
- [ ] Improve UI/UX
- [ ] Handle errors and expired stream links

---

## Project Structure

The structure may change during development, but the expected structure is:

```txt
BKApexMusic/
│
├── README.md
├── requirements.txt
├── test_drive.py
│
├── credentials/
│   └── service-account.json
│
├── backend/
│   ├── main.py
│   ├── drive_service.py
│   ├── music_indexer.py
│   └── api/
│
└── mobile-app/
    └── ...
```

> Note: Some folders may not exist yet because the project is still in the early stage.

---

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/DUTVcore/BKApexMusic.git
cd BKApexMusic
```

### 2. Create a Python virtual environment

```bash
python -m venv venv
```

Activate the virtual environment:

On Windows:

```bash
venv\Scripts\activate
```

On Linux/macOS:

```bash
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

If `requirements.txt` is not available yet, install the required Google API libraries manually:

```bash
pip install google-api-python-client google-auth google-auth-httplib2 google-auth-oauthlib
```

---

## Google Drive API Setup

To allow the backend to access music files from Google Drive:

1. Create a project in Google Cloud Console.
2. Enable Google Drive API.
3. Create a Service Account.
4. Download the Service Account key file in `.json` format.
5. Share the Google Drive music folder with the Service Account email.
6. Place the `.json` key file inside the project locally.

Example:

```txt
credentials/service-account.json
```

---

## Security Notes

Do not upload sensitive files to GitHub, especially:

```txt
service-account.json
credentials.json
.env
```

Recommended `.gitignore`:

```gitignore
credentials/
*.json
.env
venv/
__pycache__/
```

If a Service Account key is accidentally committed to GitHub, delete that key from Google Cloud Console immediately and create a new one.

---

## Running the Test Script

Run the Google Drive test script:

```bash
python test_drive.py
```

If the setup is correct, the script should print the list of music files found in the Google Drive folder.

---

## Roadmap

### Phase 1: Google Drive Storage

- [x] Create a private Google Drive music folder
- [x] Create a Google Cloud Service Account
- [x] Share the Drive folder with the Service Account
- [x] Connect Python to Google Drive API
- [x] List music files from Drive

### Phase 2: Backend API

- [ ] Build FastAPI backend
- [ ] Create music list API
- [ ] Create music streaming API
- [ ] Add metadata extraction
- [ ] Add better error handling

### Phase 3: Mobile Application

- [ ] Build basic React Native UI
- [ ] Display song list
- [ ] Build player screen
- [ ] Add playback controls
- [ ] Connect mobile app to backend

### Phase 4: Caching and Offline Mode

- [ ] Cache recently played songs
- [ ] Add offline download support
- [ ] Improve loading performance
- [ ] Support background playback

---

## Author

Developed by **DUTVcore**.

GitHub: [DUTVcore](https://github.com/DUTVcore)

---

## Notes

This project is currently a personal learning and development project.  
Some features are experimental and may change as the project evolves.