BEGIN TRANSACTION;
CREATE TABLE authorizations (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN
    ('own_channel','permission','creative_commons','public_domain','own_file')),
  channel_id TEXT, video_id TEXT,
  holder TEXT NOT NULL, evidence TEXT NOT NULL, attribution TEXT NOT NULL DEFAULT '',
  watch INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, revoked_at REAL
);
INSERT INTO "authorizations" VALUES(1,'own_file',NULL,NULL,'Me','I filmed it myself','',0,1798700947.1307757,NULL);
INSERT INTO "authorizations" VALUES(2,'own_channel','UCaaaaaaaaaaaaaaaaaaaaaa',NULL,'Me','This is my own channel','',0,1798700947.1316245,NULL);
CREATE TABLE clips (
  id INTEGER PRIMARY KEY,
  source_id INTEGER NOT NULL REFERENCES sources(id),
  start REAL NOT NULL, end REAL NOT NULL,
  score REAL NOT NULL, category TEXT NOT NULL, reasons TEXT NOT NULL DEFAULT '[]',
  text TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL, description TEXT NOT NULL, hashtags TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN
    ('proposed','rendered','duplicate','failed','rejected')),
  duplicate_of INTEGER REFERENCES clips(id),
  path TEXT, thumbnail TEXT, srt TEXT, layout TEXT, frame_hashes TEXT, error TEXT,
  created_at REAL NOT NULL, captions TEXT, revision INTEGER NOT NULL DEFAULT 0,
  UNIQUE (source_id, start, end)
);
INSERT INTO "clips" VALUES(1,1,0.0,20.0,0.4,'visual','["loudest part of a video without speech"]','','Silent','From: Silent','#visuals','rendered',NULL,'HOME/clips/clip_00001.mp4','HOME/clips/clip_00001.jpg',NULL,'blur','[16710579925595711463, 16710579925595711463, 16710579925595711463, 16710579925595711463, 16710579925595711463, 16710579925595711463, 16710579925595711463, 16710579925595711463]',NULL,1798700947.8062372,NULL,0);
CREATE TABLE events (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, level TEXT NOT NULL, subject TEXT NOT NULL, message TEXT NOT NULL
);
INSERT INTO "events" VALUES(1,1798700947.5813983,'info','ingest:1','Done in 0.0s');
INSERT INTO "events" VALUES(2,1798700947.6426542,'info','transcribe:1','Done in 0.1s');
INSERT INTO "events" VALUES(3,1798700947.8109078,'info','analyze:1','Done in 0.2s');
INSERT INTO "events" VALUES(4,1798700952.3722651,'info','render:1','Done in 4.6s');
INSERT INTO "events" VALUES(5,1798700953.1275489,'info','ingest:2','Done in 0.0s');
INSERT INTO "events" VALUES(6,1798700953.3031197,'info','transcribe:2','Done in 0.2s');
INSERT INTO "events" VALUES(7,1798700953.3237598,'info','analyze:2','Done in 0.0s');
INSERT INTO "events" VALUES(8,1798700953.3285105,'info','clip:1','Approved for youtube (dry_run, private)');
INSERT INTO "events" VALUES(9,1798700953.3350267,'info','publish:1','Done in 0.0s');
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL, target_id INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed','cancelled')),
  attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 4,
  run_after REAL NOT NULL, lease_until REAL, worker TEXT, error TEXT,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
INSERT INTO "jobs" VALUES(1,'ingest',1,'done',1,4,1798700947.5726943,NULL,'vm-27233-a72650',NULL,1798700947.5726943,1798700947.5802317);
INSERT INTO "jobs" VALUES(2,'transcribe',1,'done',1,4,1798700947.578851,NULL,'vm-27233-a72650',NULL,1798700947.578851,1798700947.6411452);
INSERT INTO "jobs" VALUES(3,'analyze',1,'done',1,4,1798700947.6397309,NULL,'vm-27233-a72650',NULL,1798700947.6397309,1798700947.8095129);
INSERT INTO "jobs" VALUES(4,'render',1,'done',1,4,1798700947.8063068,NULL,'vm-27233-a72650',NULL,1798700947.8063068,1798700952.3709033);
INSERT INTO "jobs" VALUES(5,'ingest',2,'done',1,4,1798700953.1187451,NULL,'vm-27233-08eb64',NULL,1798700953.1187451,1798700953.1264241);
INSERT INTO "jobs" VALUES(6,'transcribe',2,'done',1,4,1798700953.1252482,NULL,'vm-27233-08eb64',NULL,1798700953.1252482,1798700953.3020427);
INSERT INTO "jobs" VALUES(7,'analyze',2,'done',1,4,1798700953.3010349,NULL,'vm-27233-08eb64',NULL,1798700953.3010349,1798700953.3227141);
INSERT INTO "jobs" VALUES(8,'publish',1,'done',1,4,1798700953.3272693,NULL,'vm-27233-e9fb1f',NULL,1798700953.3272693,1798700953.333905);
INSERT INTO "jobs" VALUES(9,'ingest',3,'failed',4,4,1798700953.3376691,NULL,NULL,'ClipAgentError: ERROR: [youtube] abcdefghijk: Sign in to confirm you’re not a bot.',1798700953.3376691,1798700953.3376691);
INSERT INTO "jobs" VALUES(10,'publish',2,'failed',0,4,1.0,NULL,NULL,'NeedsReview: Check it',1.0,1.0);
CREATE TABLE publications (
  id INTEGER PRIMARY KEY,
  clip_id INTEGER NOT NULL REFERENCES clips(id),
  platform TEXT NOT NULL CHECK (platform IN ('youtube','instagram')),
  mode TEXT NOT NULL CHECK (mode IN ('dry_run','live')),
  status TEXT NOT NULL CHECK (status IN
    ('approved','uploading','dry_run_ok','published','failed','needs_review','cancelled')),
  privacy TEXT NOT NULL,
  scheduled_at REAL, approved_at REAL NOT NULL, published_at REAL,
  remote_state TEXT NOT NULL DEFAULT '{}', remote_id TEXT, remote_url TEXT, error TEXT,
  UNIQUE (clip_id, platform)
);
INSERT INTO "publications" VALUES(1,1,'youtube','dry_run','dry_run_ok','private',NULL,1798700953.3270047,NULL,'{}',NULL,NULL,NULL);
INSERT INTO "publications" VALUES(2,1,'instagram','live','needs_review','public',NULL,1.0,NULL,'{}',NULL,NULL,'Check it');
CREATE TABLE sources (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('youtube','file')),
  external_id TEXT NOT NULL UNIQUE,
  url TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
  channel_id TEXT, channel_name TEXT, license TEXT,
  authorization_id INTEGER NOT NULL REFERENCES authorizations(id),
  path TEXT, sha256 TEXT UNIQUE, duration REAL,
  status TEXT NOT NULL DEFAULT 'queued', error TEXT,
  created_at REAL NOT NULL
);
INSERT INTO "sources" VALUES(1,'file','file:2a625043076268a822d13b21d2763ed3f009f01aed9ca70ba1f28ecddb7af981','','Silent',NULL,NULL,NULL,1,'HOME/sources/2a625043076268a8.mp4','2a625043076268a822d13b21d2763ed3f009f01aed9ca70ba1f28ecddb7af981',20.0,'ready',NULL,1798700947.5724747);
INSERT INTO "sources" VALUES(2,'file','file:0205929b30f1e6e9c492bc853fc3d0ae7c471428bac1640a1b7a87dfb9b3a1cb','','Dull',NULL,NULL,NULL,1,'HOME/sources/0205929b30f1e6e9.mp4','0205929b30f1e6e9c492bc853fc3d0ae7c471428bac1640a1b7a87dfb9b3a1cb',21.0,'no_highlights',NULL,1798700953.1185374);
INSERT INTO "sources" VALUES(3,'youtube','youtube:abcdefghijk','https://www.youtube.com/watch?v=abcdefghijk','',NULL,NULL,NULL,2,NULL,NULL,NULL,'failed','ERROR: [youtube] abcdefghijk: Sign in to confirm you’re not a bot.',1798700953.3376355);
CREATE TABLE transcripts (
  source_id INTEGER PRIMARY KEY REFERENCES sources(id),
  backend TEXT NOT NULL, language TEXT NOT NULL, words TEXT NOT NULL, created_at REAL NOT NULL
);
INSERT INTO "transcripts" VALUES(1,'none','und','[]',1798700947.6365001);
INSERT INTO "transcripts" VALUES(2,'subtitles','und','[[0.0, 0.444, "and", 1.0], [0.444, 1.0, "then", 1.0], [1.0, 1.444, "the", 1.0], [1.444, 1.778, "of", 1.0], [1.778, 2.0, "a", 1.0], [4.0, 4.444, "and", 1.0], [4.444, 5.0, "then", 1.0], [5.0, 5.444, "the", 1.0], [5.444, 5.778, "of", 1.0], [5.778, 6.0, "a", 1.0], [8.0, 8.444, "and", 1.0], [8.444, 9.0, "then", 1.0], [9.0, 9.444, "the", 1.0], [9.444, 9.778, "of", 1.0], [9.778, 10.0, "a", 1.0], [12.0, 12.444, "and", 1.0], [12.444, 13.0, "then", 1.0], [13.0, 13.444, "the", 1.0], [13.444, 13.778, "of", 1.0], [13.778, 14.0, "a", 1.0], [16.0, 16.444, "and", 1.0], [16.444, 17.0, "then", 1.0], [17.0, 17.444, "the", 1.0], [17.444, 17.778, "of", 1.0], [17.778, 18.0, "a", 1.0]]',1798700953.2987285);
CREATE TABLE workers (name TEXT PRIMARY KEY, seen_at REAL NOT NULL);
CREATE UNIQUE INDEX jobs_active ON jobs (kind, target_id) WHERE status IN ('queued','running');
CREATE INDEX jobs_ready ON jobs (status, run_after);
COMMIT;
PRAGMA user_version=2;
