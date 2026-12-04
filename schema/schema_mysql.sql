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


-- My Courses (Blackboard-style learning): content, announcements, discussions,
-- assignments and submissions, quizzes, grade weights and attendance.
CREATE TABLE IF NOT EXISTS learning_files (
    file_id INT AUTO_INCREMENT PRIMARY KEY,
    file_name VARCHAR(200) NOT NULL,
    size_bytes INT NOT NULL,
    data LONGBLOB NOT NULL,
    uploaded_by INT NULL,
    uploaded_at DATETIME NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS course_staff (
    course_id INT NOT NULL,
    user_id INT NOT NULL,
    staff_role VARCHAR(32) NOT NULL DEFAULT 'Instructor',
    PRIMARY KEY (course_id, user_id),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS course_content (
    content_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    week TINYINT NOT NULL DEFAULT 0,
    title VARCHAR(160) NOT NULL,
    kind ENUM('File', 'Link', 'Note') NOT NULL DEFAULT 'File',
    body TEXT NOT NULL,
    url VARCHAR(500) NOT NULL DEFAULT '',
    file_id INT NULL,
    visible TINYINT(1) NOT NULL DEFAULT 1,
    created_by INT NULL,
    created_at DATETIME NOT NULL,
    INDEX idx_content_course (course_id, week),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES learning_files(file_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS announcements (
    announcement_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    author_id INT NULL,
    title VARCHAR(160) NOT NULL,
    body TEXT NOT NULL,
    pinned TINYINT(1) NOT NULL DEFAULT 0,
    posted_at DATETIME NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS discussion_threads (
    thread_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    author_id INT NULL,
    title VARCHAR(160) NOT NULL,
    body TEXT NOT NULL,
    pinned TINYINT(1) NOT NULL DEFAULT 0,
    locked TINYINT(1) NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL,
    last_activity DATETIME NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS discussion_posts (
    post_id INT AUTO_INCREMENT PRIMARY KEY,
    thread_id INT NOT NULL,
    author_id INT NULL,
    body TEXT NOT NULL,
    posted_at DATETIME NOT NULL,
    FOREIGN KEY (thread_id) REFERENCES discussion_threads(thread_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS assignments (
    assignment_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    title VARCHAR(160) NOT NULL,
    instructions TEXT NOT NULL,
    category ENUM('Assignment', 'Lab', 'Project') NOT NULL DEFAULT 'Assignment',
    points DECIMAL(7,2) NOT NULL CHECK (points > 0),
    due_at DATETIME NOT NULL,
    late_days TINYINT NOT NULL DEFAULT 3,
    late_penalty DECIMAL(5,2) NOT NULL DEFAULT 10,
    file_id INT NULL,
    published TINYINT(1) NOT NULL DEFAULT 1,
    created_by INT NULL,
    created_at DATETIME NOT NULL,
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS submissions (
    submission_id INT AUTO_INCREMENT PRIMARY KEY,
    assignment_id INT NOT NULL,
    student_id INT NOT NULL,
    text MEDIUMTEXT NOT NULL,
    file_id INT NULL,
    submitted_at DATETIME NULL,
    attempt INT NOT NULL DEFAULT 1,
    score DECIMAL(7,2) NULL,
    feedback TEXT NOT NULL,
    graded_by INT NULL,
    graded_at DATETIME NULL,
    UNIQUE KEY uq_submission (assignment_id, student_id),
    FOREIGN KEY (assignment_id) REFERENCES assignments(assignment_id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS quizzes (
    quiz_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    title VARCHAR(160) NOT NULL,
    description TEXT NOT NULL,
    category ENUM('Quiz', 'Midterm', 'Final') NOT NULL DEFAULT 'Quiz',
    opens_at DATETIME NOT NULL,
    closes_at DATETIME NOT NULL,
    time_limit INT NOT NULL DEFAULT 20,
    max_attempts TINYINT NOT NULL DEFAULT 1,
    show_answers TINYINT(1) NOT NULL DEFAULT 1,
    published TINYINT(1) NOT NULL DEFAULT 1,
    location VARCHAR(120) NOT NULL DEFAULT '',
    created_by INT NULL,
    created_at DATETIME NOT NULL,
    CHECK (opens_at < closes_at),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS quiz_questions (
    question_id INT AUTO_INCREMENT PRIMARY KEY,
    quiz_id INT NOT NULL,
    position INT NOT NULL DEFAULT 0,
    kind ENUM('MCQ', 'TF', 'Short') NOT NULL,
    prompt TEXT NOT NULL,
    choices JSON NOT NULL,
    answer VARCHAR(500) NOT NULL DEFAULT '',
    points DECIMAL(6,2) NOT NULL DEFAULT 1,
    FOREIGN KEY (quiz_id) REFERENCES quizzes(quiz_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS quiz_attempts (
    attempt_id INT AUTO_INCREMENT PRIMARY KEY,
    quiz_id INT NOT NULL,
    student_id INT NOT NULL,
    started_at DATETIME NOT NULL,
    submitted_at DATETIME NULL,
    answers JSON NOT NULL,
    auto_score DECIMAL(7,2) NULL,
    manual_score DECIMAL(7,2) NULL,
    score DECIMAL(7,2) NULL,
    needs_review TINYINT(1) NOT NULL DEFAULT 0,
    feedback TEXT NOT NULL,
    INDEX idx_attempts (quiz_id, student_id),
    FOREIGN KEY (quiz_id) REFERENCES quizzes(quiz_id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS grade_weights (
    course_id INT NOT NULL,
    category VARCHAR(16) NOT NULL,
    weight DECIMAL(5,2) NOT NULL,
    PRIMARY KEY (course_id, category),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS attendance_sessions (
    session_id INT AUTO_INCREMENT PRIMARY KEY,
    course_id INT NOT NULL,
    class_date DATE NOT NULL,
    time_slot VARCHAR(32) NOT NULL DEFAULT '',
    opened_at DATETIME NOT NULL,
    closes_at DATETIME NOT NULL,
    secret CHAR(32) NOT NULL,               -- HMAC key for the 30-second check-in codes
    created_by INT NULL,
    UNIQUE KEY uq_class (course_id, class_date, time_slot),
    FOREIGN KEY (course_id) REFERENCES courses(course_id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS attendance_records (
    session_id INT NOT NULL,
    student_id INT NOT NULL,
    status ENUM('Present', 'Late', 'Absent', 'Excused') NOT NULL,
    method VARCHAR(16) NOT NULL DEFAULT 'Manual',
    checked_at DATETIME NULL,
    PRIMARY KEY (session_id, student_id),
    FOREIGN KEY (session_id) REFERENCES attendance_sessions(session_id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;
