-- Run once after setup.sql as a MySQL administrator (MySQL 8.0.18+).
-- Save the password printed by CREATE USER for the Oracle Linux installer.
-- You can replace % throughout with the app host/IP allowed to reach MySQL.
CREATE USER 'pearl_app'@'%' IDENTIFIED BY RANDOM PASSWORD REQUIRE SSL;
GRANT SELECT ON pearl_dental.dentists TO 'pearl_app'@'%';
GRANT SELECT ON pearl_dental.hours TO 'pearl_app'@'%';
GRANT SELECT, INSERT ON pearl_dental.patients TO 'pearl_app'@'%';
GRANT SELECT, INSERT, DELETE ON pearl_dental.appointments TO 'pearl_app'@'%';
