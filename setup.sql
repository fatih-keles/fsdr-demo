-- Pearl Dental demo, MySQL 8. Run as a database administrator.
-- Re-running extends the sample calendar while preserving existing bookings.
CREATE DATABASE IF NOT EXISTS pearl_dental CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE pearl_dental;

CREATE TABLE IF NOT EXISTS dentists (
    id TINYINT UNSIGNED PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    specialty VARCHAR(80) NOT NULL
) ENGINE=InnoDB;

-- WEEKDAY() returns 0 for Monday through 6 for Sunday. A missing row is a day off.
CREATE TABLE IF NOT EXISTS hours (
    dentist_id TINYINT UNSIGNED NOT NULL,
    weekday TINYINT UNSIGNED NOT NULL,
    opens TIME NOT NULL,
    break_start TIME NOT NULL,
    break_end TIME NOT NULL,
    closes TIME NOT NULL,
    PRIMARY KEY (dentist_id, weekday),
    FOREIGN KEY (dentist_id) REFERENCES dentists (id),
    CHECK (weekday <= 6),
    CHECK (opens < break_start AND break_start < break_end AND break_end < closes)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS patients (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(254) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NULL COMMENT 'NULL disables sign-in for fictional patients'
) ENGINE=InnoDB;

-- Every visit takes 30 minutes. Both unique keys arbitrate concurrent bookings.
CREATE TABLE IF NOT EXISTS appointments (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    patient_id INT UNSIGNED NOT NULL,
    dentist_id TINYINT UNSIGNED NOT NULL,
    starts_at DATETIME NOT NULL COMMENT 'Dubai local time (UTC+04:00)',
    reason VARCHAR(80) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY dentist_slot (dentist_id, starts_at),
    UNIQUE KEY patient_slot (patient_id, starts_at),
    FOREIGN KEY (patient_id) REFERENCES patients (id),
    FOREIGN KEY (dentist_id) REFERENCES dentists (id),
    CHECK (MINUTE(starts_at) IN (0, 30) AND SECOND(starts_at) = 0)
) ENGINE=InnoDB;

START TRANSACTION;

INSERT INTO dentists (id, name, specialty) VALUES
    (1, 'Dr. Layla Mansour', 'General Dentistry'),
    (2, 'Dr. James Wilson', 'Orthodontics'),
    (3, 'Dr. Priya Nair', 'Pediatric Dentistry'),
    (4, 'Dr. Omar Haddad', 'Cosmetic Dentistry'),
    (5, 'Dr. Hana Kim', 'Periodontics')
ON DUPLICATE KEY UPDATE id = dentists.id;

INSERT INTO hours (dentist_id, weekday, opens, break_start, break_end, closes)
WITH shifts AS (
    SELECT 1 AS dr, 0 AS first_day, '09:00' AS t1, '12:00' AS t2, '13:00' AS t3, '17:00' AS t4
    UNION ALL SELECT 2, 1, '10:00', '13:00', '14:00', '18:00'
    UNION ALL SELECT 3, 1, '08:30', '11:30', '12:30', '16:30'
    UNION ALL SELECT 4, 0, '11:00', '14:00', '15:00', '19:00'
    UNION ALL SELECT 5, 0, '09:30', '12:30', '13:30', '17:30'
), workdays AS (
    SELECT 0 AS n UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3 UNION ALL SELECT 4
)
SELECT dr, first_day + n, t1, t2, t3, t4
FROM shifts CROSS JOIN workdays
WHERE TRUE
ON DUPLICATE KEY UPDATE dentist_id = hours.dentist_id;

-- Stable fictional identities let repeat visits appear under the same patient.
INSERT INTO patients (name, email)
WITH RECURSIVE people AS (
    SELECT 0 AS n UNION ALL SELECT n + 1 FROM people WHERE n < 299
)
SELECT CONCAT(
           ELT(1 + MOD(n, 15), 'Amal', 'Yusuf', 'Claire', 'Adam', 'Mira', 'Sara', 'Zain',
               'Noor', 'Omar', 'Lina', 'Samir', 'Maya', 'Daniel', 'Ali', 'Sofia'),
           ' ',
           ELT(1 + n DIV 15, 'Hassan', 'Rahman', 'Khan', 'Patel', 'Farouk', 'Davis', 'Nasser',
               'Malik', 'Abboud', 'Walker', 'D''Souza', 'Fernandes', 'Thomas', 'Saeed',
               'Ahmed', 'Bennett', 'Mathew', 'Aziz', 'Morgan', 'Karim')
       ),
       CONCAT('demo.patient.', n, '@example.com')
FROM people
WHERE TRUE
ON DUPLICATE KEY UPDATE id = patients.id;

-- Seed last week and the next four weeks, including today. Ranking by a stable
-- value picks two different slots per shift each day, even on repeat imports.
SET @today = DATE(UTC_TIMESTAMP() + INTERVAL 4 HOUR);
INSERT INTO appointments (patient_id, dentist_id, starts_at, reason, created_at)
WITH RECURSIVE dates AS (
    SELECT @today - INTERVAL 7 DAY AS visit_date
    UNION ALL SELECT visit_date + INTERVAL 1 DAY FROM dates WHERE visit_date < @today + INTERVAL 27 DAY
), half_hours AS (
    SELECT 0 AS n UNION ALL SELECT n + 1 FROM half_hours WHERE n < 47
), times AS (
    SELECT SEC_TO_TIME(n * 1800) AS t FROM half_hours
), ranked AS (
    SELECT visit_date, dentist_id, t, IF(t < break_start, 0, 2) AS shift_offset,
           ROW_NUMBER() OVER (
               PARTITION BY visit_date, dentist_id, t < break_start
               ORDER BY CRC32(CONCAT_WS('/', visit_date, dentist_id, t)), t
           ) AS rn
    FROM dates
    JOIN hours ON hours.weekday = WEEKDAY(visit_date)
    JOIN times ON (t >= opens AND t < break_start) OR (t >= break_end AND t < closes)
    WHERE dentist_id BETWEEN 1 AND 5
), visits AS (
    SELECT visit_date, dentist_id, t, shift_offset + rn AS visit_number
    FROM ranked WHERE rn <= 2
)
SELECT p.id, dentist_id, TIMESTAMP(visit_date, t),
       CASE dentist_id
           WHEN 1 THEN ELT(visit_number, 'Dental checkup', 'Cleaning', 'Filling review', 'Tooth sensitivity')
           WHEN 2 THEN ELT(visit_number, 'Braces adjustment', 'Aligner review', 'Retainer fitting', 'Orthodontic consultation')
           WHEN 3 THEN ELT(visit_number, 'First dental visit', 'Fluoride treatment', 'Child checkup', 'Sealant review')
           WHEN 4 THEN ELT(visit_number, 'Whitening consultation', 'Veneer review', 'Bonding review', 'Smile consultation')
           WHEN 5 THEN ELT(visit_number, 'Gum checkup', 'Implant review', 'Gum evaluation', 'Follow-up visit')
       END,
       CURRENT_TIMESTAMP - INTERVAL (GREATEST(DATEDIFF(@today, visit_date), 0) + visit_number) DAY
FROM visits
JOIN patients p ON p.email = CONCAT('demo.patient.',
    MOD(TO_DAYS(visit_date) * 20 + (dentist_id - 1) * 4 + visit_number - 1, 300), '@example.com')
WHERE p.password_hash IS NULL
ON DUPLICATE KEY UPDATE id = appointments.id;

COMMIT;
