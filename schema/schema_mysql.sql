-- MySQL 8.0 Production Schema (Smart University Resource Optimizer)
CREATE TABLE IF NOT EXISTS users (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(64) NOT NULL UNIQUE,
    full_name VARCHAR(120) NOT NULL,
    role ENUM('Student', 'Faculty', 'Administrator') NOT NULL,
    password_hash VARCHAR(255) NULL,  -- pbkdf2_sha256$iterations$salt$hash
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    must_change_password TINYINT(1) NOT NULL DEFAULT 0,
    failed_attempts INT NOT NULL DEFAULT 0,
    locked_until DATETIME NULL,
    last_login DATETIME NULL,
    password_changed_at DATETIME NULL,
    totp_secret VARCHAR(64) NULL,          -- base32 TOTP key (2-step verification)
    totp_enabled TINYINT(1) NOT NULL DEFAULT 0,
    recovery_codes TEXT NULL               -- JSON list of SHA-256 hashes of one-time codes
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS facilities (
    facility_id INT AUTO_INCREMENT PRIMARY KEY,
    room_code VARCHAR(32) NOT NULL UNIQUE,
    facility_name VARCHAR(120) NOT NULL,
    facility_type ENUM('Computer Lab', 'Study Room', 'AI Research Lab', 'Hardware Workshop') NOT NULL,
    building VARCHAR(64) NOT NULL,
    capacity INT NOT NULL,
    gpu_model VARCHAR(64) NOT NULL,
    gpu_vram_gb INT NOT NULL,
    display_panel ENUM('IPS', 'OLED', 'TN', 'VA') NOT NULL,
    ram_gb INT NOT NULL,
    installed_software VARCHAR(255) NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS time_slots (
    slot_id INT AUTO_INCREMENT PRIMARY KEY,
    label VARCHAR(32) NOT NULL UNIQUE,
    start_time CHAR(5) NOT NULL,
    end_time CHAR(5) NOT NULL,
    is_active TINYINT(1) NOT NULL DEFAULT 1,
    CHECK (start_time < end_time)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS bookings (
    booking_id INT AUTO_INCREMENT PRIMARY KEY,
    facility_id INT NOT NULL,
    user_id INT NOT NULL,
    booking_date DATE NOT NULL,
    time_slot VARCHAR(32) NOT NULL,
    purpose VARCHAR(255) NOT NULL,
    status ENUM('Confirmed', 'Cancelled') NOT NULL DEFAULT 'Confirmed',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    -- 1 while the booking is Confirmed, NULL once Cancelled. MySQL treats NULLs
    -- as distinct in a UNIQUE index, so only *active* bookings can clash and the
    -- same room/date/slot can be booked and cancelled any number of times.
    active_flag TINYINT GENERATED ALWAYS AS (IF(status = 'Confirmed', 1, NULL)) STORED,
    CONSTRAINT uq_active_facility_slot UNIQUE (facility_id, booking_date, time_slot, active_flag),
    FOREIGN KEY (facility_id) REFERENCES facilities(facility_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id)
) ENGINE=InnoDB;

-- Academic calendar: two terms a year, courses imported from Blackboard Learn
CREATE TABLE IF NOT EXISTS terms (
    term_id INT AUTO_INCREMENT PRIMARY KEY,
    code VARCHAR(16) NOT NULL UNIQUE,            -- e.g. 2026-1
    name VARCHAR(80) NOT NULL,
    academic_year VARCHAR(16) NOT NULL,
    term_number TINYINT NOT NULL CHECK (term_number IN (1, 2)),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    bb_term_id VARCHAR(64) NULL,
    CHECK (start_date < end_date)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS courses (
    course_id INT AUTO_INCREMENT PRIMARY KEY,
    term_id INT NOT NULL,
    course_code VARCHAR(16) NOT NULL,
    section VARCHAR(8) NOT NULL,
    title VARCHAR(160) NOT NULL,
    department VARCHAR(80) NOT NULL DEFAULT '',
    instructor VARCHAR(160) NOT NULL DEFAULT '',
    enrolled INT NOT NULL DEFAULT 0,
    kind ENUM('Lecture', 'Lab', 'Seminar') NOT NULL DEFAULT 'Lecture',
    meetings_per_week TINYINT NOT NULL DEFAULT 2,
    needs VARCHAR(16) NOT NULL DEFAULT '',
    bb_course_id VARCHAR(64) NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'Blackboard',
    UNIQUE KEY uq_course_section (term_id, course_code, section),
    FOREIGN KEY (term_id) REFERENCES terms(term_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS course_meetings (
    meeting_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    term_id INT NOT NULL,
    facility_id INT NOT NULL,
    weekday TINYINT NOT NULL CHECK (weekday BETWEEN 0 AND 6),   -- 0 = Monday
    time_slot VARCHAR(32) NOT NULL,
    UNIQUE KEY uq_room_week_slot (term_id, facility_id, weekday, time_slot),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (term_id) REFERENCES terms(term_id) ON DELETE CASCADE,
    FOREIGN KEY (facility_id) REFERENCES facilities(facility_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- AI advisor: course registrations and passed courses per student
CREATE TABLE IF NOT EXISTS registrations (
    registration_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    course_id INT NOT NULL,
    term_id INT NOT NULL,
    course_code VARCHAR(16) NOT NULL,
    registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_student_course_term (user_id, term_id, course_code),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (term_id) REFERENCES terms(term_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS student_programs (
    user_id INT PRIMARY KEY,
    program VARCHAR(8) NOT NULL DEFAULT 'CS',   -- CS, AI, CIS or CYS
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS completed_courses (
    user_id INT NOT NULL,
    course_code VARCHAR(16) NOT NULL,
    grade VARCHAR(4) NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, course_code),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id INT AUTO_INCREMENT PRIMARY KEY,
    event_type VARCHAR(32) NOT NULL,
    booking_id INT NOT NULL,
    facility_id INT NOT NULL,
    user_id INT NOT NULL,
    details VARCHAR(255) NOT NULL,
    logged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- Security Center: sign-in sessions, security events, alerts, policy, password history.
CREATE TABLE IF NOT EXISTS login_sessions (
    session_id INT AUTO_INCREMENT PRIMARY KEY,
    token VARCHAR(64) NOT NULL UNIQUE,
    user_id INT NOT NULL,
    started_at DATETIME NOT NULL,
    last_seen DATETIME NOT NULL,
    ended_at DATETIME NULL,
    end_reason VARCHAR(40) NULL,
    device VARCHAR(120) NOT NULL DEFAULT '',
    used_2fa TINYINT(1) NOT NULL DEFAULT 0,
    INDEX idx_sessions_user (user_id, started_at),
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS security_events (
    event_id INT AUTO_INCREMENT PRIMARY KEY,
    occurred_at DATETIME NOT NULL,
    user_id INT NULL,
    username VARCHAR(64) NOT NULL DEFAULT '',
    event_type VARCHAR(32) NOT NULL,
    severity ENUM('info', 'warning', 'critical') NOT NULL DEFAULT 'info',
    device VARCHAR(120) NOT NULL DEFAULT '',
    details VARCHAR(255) NOT NULL DEFAULT '',
    session_id INT NULL,
    INDEX idx_secevents_time (occurred_at),
    INDEX idx_secevents_user (username, occurred_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS security_alerts (
    alert_id INT AUTO_INCREMENT PRIMARY KEY,
    created_at DATETIME NOT NULL,
    user_id INT NULL,
    username VARCHAR(64) NOT NULL DEFAULT '',
    alert_type VARCHAR(40) NOT NULL,
    severity ENUM('info', 'warning', 'critical') NOT NULL,
    message VARCHAR(255) NOT NULL,
    status ENUM('Open', 'Acknowledged') NOT NULL DEFAULT 'Open',
    acknowledged_by VARCHAR(64) NULL,
    acknowledged_at DATETIME NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS security_settings (
    `key` VARCHAR(64) PRIMARY KEY,
    value VARCHAR(255) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS password_history (
    user_id INT NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    changed_at DATETIME NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Added by app/people.py: sign-up identity, faculty profile, promotions, teaching.
ALTER TABLE users
    ADD COLUMN email VARCHAR(190) NULL UNIQUE,
    ADD COLUMN university_id VARCHAR(16) NULL UNIQUE,
    ADD COLUMN title VARCHAR(20) NOT NULL DEFAULT '',
    ADD COLUMN department VARCHAR(120) NOT NULL DEFAULT '',
    ADD COLUMN office VARCHAR(120) NOT NULL DEFAULT '',
    ADD COLUMN phone VARCHAR(20) NOT NULL DEFAULT '',
    ADD COLUMN signup_status ENUM('pending', 'approved') NULL,
    ADD COLUMN created_at DATETIME NULL;

CREATE TABLE IF NOT EXISTS role_offers (
    offer_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    from_role ENUM('Student', 'Faculty', 'Administrator') NOT NULL,
    to_role ENUM('Student', 'Faculty', 'Administrator') NOT NULL,
    message VARCHAR(255) NOT NULL DEFAULT '',
    offered_by INT NULL,
    offered_by_name VARCHAR(160) NOT NULL DEFAULT '',
    status ENUM('Pending', 'Accepted', 'Declined', 'Withdrawn', 'Expired') NOT NULL DEFAULT 'Pending',
    created_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    responded_at DATETIME NULL,
    response_note VARCHAR(255) NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS course_instructors (
    course_id INT NOT NULL,
    user_id INT NOT NULL,
    PRIMARY KEY (course_id, user_id),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS office_hours (
    office_hour_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    weekday TINYINT NOT NULL,
    start_time CHAR(5) NOT NULL,
    end_time CHAR(5) NOT NULL,
    location VARCHAR(120) NOT NULL DEFAULT '',
    mode ENUM('In person', 'Online', 'In person or online') NOT NULL DEFAULT 'In person',
    note VARCHAR(255) NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;
