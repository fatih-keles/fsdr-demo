# Pearl Dental · FSDR demo

A small dental appointment app for an existing Oracle Linux 9 Nginx host and a separate MySQL server. Patients can register, log in, view five dentists’ calendars, book a 30-minute visit, see their reference number and cancel a future visit. The calendar shows six weeks in Dubai time.

The web app uses **HTTP on port 80**. No web certificate is needed. Set the load balancer listener and Nginx backend to HTTP port 80 and preserve the `/dental/` path. Disable any redirect to HTTPS for this demo.

**Updating a previous installation?** Extract the new archive, then run `sudo bash deploy/install.sh` from the extracted folder. Skip the SQL scripts. The installer keeps your database credentials. The app ignores the old `secure_cookie` setting and uses a new session cookie, so sign in again.

![Pearl Dental appointment calendar](docs/calendar.png)

## 1. Copy the demo to the web server

The examples assume the Oracle Linux login is `opc`. Replace `OEL_PRIVATE_IP` with the SSH destination you normally use. If you already cloned the project on the server, skip the transfer and use the checkout directory.

From a local Git checkout, build the deployment package from the latest commit. Skip this command if you already have the archive.

```bash
git archive --format=tar.gz --prefix=fsdr-demo/ --output=fsdr-demo.tar.gz HEAD
```

```bash
# On your workstation, from the project directory
scp fsdr-demo.tar.gz opc@OEL_PRIVATE_IP:~/

# On Oracle Linux, as opc
cd ~
tar -xzf fsdr-demo.tar.gz
cd fsdr-demo
```

Use Oracle Linux 9.4 or newer, an existing Nginx service on port 80, and MySQL 8.0.18+ with TLS. The installer uses DNF and PyPI. The [Oracle Linux Python guide](https://docs.oracle.com/en/operating-systems/oracle-linux/9/python/OL9-PYTHON.pdf) covers the versioned Python 3.12 packages. No Node.js, Docker or external asset service is needed.

## 2. Create the database and app account

In your existing **mysql command-line client** on the web server, use an administrator connection that can create a database, create users and grant privileges. Check that you are on the intended writable instance and that `pearl_dental` and `pearl_app` are unused on first install. Use the full paths below if the files are under `/home/opc/fsdr-demo`. Each SOURCE command goes on its own line.

```sql
SELECT @@hostname, @@version, @@global.read_only;
SOURCE /home/opc/fsdr-demo/setup.sql
SOURCE /home/opc/fsdr-demo/create-user.sql
```

**Save the generated password** shown by the second script for the installer. Run `create-user.sql` once. It creates a dedicated account with read access to calendars, read and insert access to patients, and read, insert and delete access to appointments. The account requires TLS. The supplied host pattern `%` accommodates a changed application IP after recovery. Limit port 3306 to the web hosts on the private network. You can also replace every `%` in the account script with the permitted source host before running it. See [MySQL random password generation](https://dev.mysql.com/doc/refman/8.0/en/password-management.html) and [MySQL HeatWave transport encryption](https://docs.oracle.com/en-us/iaas/mysql-database/doc/features-mysql-heatwave-service.html).

If you prefer a shell, replace the host and administrator name and run these from the extracted directory **instead of** the SOURCE commands.

```bash
mysql --ssl-mode=REQUIRED -h MYSQL_PRIVATE_HOST -u ADMIN -p < setup.sql
mysql --ssl-mode=REQUIRED -h MYSQL_PRIVATE_HOST -u ADMIN -p --table < create-user.sql
```

On a fresh import, `setup.sql` creates 5 dentists, 25 weekly shifts, 300 fictional patients with login disabled and 500 visits over the past week and the next four weeks. The script can be rerun to extend sample data without dropping tables or replacing bookings. The calendar keeps working after the sample visits run out. Each dentist has a lunch break and days off. Database constraints prevent both a dentist and a patient from being booked twice at the same time.

## 3. Install on Oracle Linux

From a normal shell on the web server, run the installer interactively.

```bash
cd ~/fsdr-demo
sudo bash deploy/install.sh
```

- Enter the private MySQL address, port (normally 3306), `pearl_app` and the password from MySQL. Keep administrator credentials out of the app.
- The installer only requests MySQL connection details. The database connection still uses TLS without requiring you to provide a certificate. By default, the app does not verify the database server identity. If you already configured `db_ca`, the app keeps using it.
- HTTP leaves web passwords and [session cookies](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Cookies#block_access_to_your_cookies) unencrypted in transit. Restrict access to demo participants. Use fictional details and a unique, throwaway password.

The installer runs Gunicorn under a dedicated account on `127.0.0.1:8173`, enables the `pearl-dental` systemd service and adds a location under `/dental/`. Your static page stays on `/`. It checks Nginx configuration before reload and enables the persistent SELinux boolean `httpd_can_network_connect` when SELinux is enabled. This allows network connections from web server processes. No additional inbound port is needed.

If the existing Nginx server does not load `/etc/nginx/default.d/*.conf`, put the following line **inside the existing port 80 server block** serving the load balancer and rerun the installer. Avoid adding a second include if the wildcard is already present.

```nginx
include /etc/nginx/default.d/pearl-dental.conf;
```

Open **http://YOUR-LB-HOST/dental/**. Use **Sign up** to create a fictional patient such as `demo.visitor@example.com`. The seeded patients have no passwords. A visitor can also select a time first, then log in or sign up. A slot is reserved only after confirmation.

## 4. Show recovery

1. Route `/dental/` unchanged to Nginx on port 80. For an [OCI HTTP backend health check](https://docs.oracle.com/en-us/iaas/Content/Balance/Tasks/load_balancer_health_management.htm), use `/dental/healthz` and expect HTTP 200. The app checks the schema and MySQL read-only flags without writing a probe row. A read-only or unreachable database gives HTTP 503. If this backend set also serves other sites, a failed check affects the entire set.
2. Book a visit and record its reference from **My appointments**. Confirm a second account sees that time as unavailable.
3. Use your existing FSDR plan. The app does not configure infrastructure, replication or database promotion. Ensure the recovered server has the app files, service, configuration and Nginx snippet. If you previously configured a MySQL CA file, copy it as well. The recovered MySQL system needs the database, account and grants. Avoid re-seeding the recovered copy.
4. If the writable endpoint changes, update `db_host` in `/etc/pearl-dental/config.json` using `sudoedit` and restart the service. If relying on DNS, confirm that it resolves to the new writer. Keep the same signing key and browser hostname for session continuity, or log in again.
5. Verify the same reference and time after recovery. Cancel the appointment, then rebook the released time to demonstrate writes to the recovered database.

```bash
sudo systemctl restart pearl-dental    # after changing configuration
curl -i http://127.0.0.1/dental/healthz
sudo systemctl status pearl-dental --no-pager
sudo journalctl -u pearl-dental -n 30 --no-pager
```

To check a particular visit from MySQL, substitute the numeric portion of the displayed reference for 501.

```sql
SELECT a.id, d.name AS dentist, a.starts_at, a.reason
FROM pearl_dental.appointments a
JOIN pearl_dental.dentists d ON d.id = a.dentist_id
WHERE a.id = 501;
```

## Files and tests

- The app lives in `/opt/pearl-dental` on the deployed web server. Re-running the installer updates the app while keeping the existing credentials and Nginx snippet. Keep `/etc/pearl-dental/config.json` private.
- [Artwork and font credits](docs/artwork.md) describe the self-hosted assets.
- The integration tests create accounts. Run them only against a disposable MySQL instance initialized with both SQL files. Use a private JSON config with the same keys as [deploy/configure.py](deploy/configure.py) and a separate signing key.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
PEARL_TEST_CONFIG=/path/to/disposable.json .venv/bin/python -m unittest discover -s tests -v
```
