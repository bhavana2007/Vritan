"""Restore a decrypted VRITAN backup into a new, loopback-only test instance."""

import argparse
from collections import defaultdict
import hashlib
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import secrets

import pymysql


def escape(name):
    return chr(96) + name.replace(chr(96), chr(96) * 2) + chr(96)


def definitions(dump):
    tables={}
    name=None
    for raw in dump.read_bytes().splitlines():
        if line:=re.match(br'CREATE TABLE \x60([a-zA-Z0-9_]+)\x60 \($', raw):
            name=line.group(1).decode()
            tables[name]=[raw.decode('utf-8')]
        elif name:
            tables[name].append(raw.decode('utf-8'))
            if raw.endswith(b';'):
                name=None
    return {name:'\n'.join(lines).removesuffix(';') for name,lines in tables.items()}


def foreign_keys(cur):
    cur.execute("""SELECT TABLE_NAME,CONSTRAINT_NAME,COLUMN_NAME,REFERENCED_TABLE_NAME,REFERENCED_COLUMN_NAME
                   FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA='medilocker'
                   AND REFERENCED_TABLE_SCHEMA='medilocker' ORDER BY TABLE_NAME,CONSTRAINT_NAME,ORDINAL_POSITION""")
    groups=defaultdict(list)
    for t,n,c,p,r in cur.fetchall():
        groups[(t,n,p)].append((c,r))
    results={}
    for (t,n,p),cols in groups.items():
        present=' AND '.join('c.'+escape(c)+' IS NOT NULL' for c,_ in cols)
        matches=' AND '.join('c.'+escape(c)+'=p.'+escape(r) for c,r in cols)
        cur.execute(f'SELECT COUNT(*) FROM {escape(t)} c WHERE {present} AND NOT EXISTS (SELECT 1 FROM {escape(p)} p WHERE {matches})')
        results[t+'/'+n]=cur.fetchone()[0]
    return results

def restore_and_check(source):
    work=Path(tempfile.mkdtemp(prefix='backup-restore-',dir=private)).resolve()
    assert work.is_relative_to(private.resolve())
    data=work/'data'
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0))
        port=probe.getsockname()[1]
    assert port>=20000
    install=subprocess.run([str(binaries/'mariadb-install-db.exe'),f'--datadir={data}','--skip-networking','--silent'],
                           cwd=work,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,timeout=45)
    assert install.returncode==0
    password=secrets.token_hex(32)
    boot_sql=f"""UPDATE mysql.global_priv SET Priv=JSON_SET(JSON_REMOVE(Priv,'$.auth_or'),'$.plugin','mysql_native_password','$.authentication_string',PASSWORD('{password}')) WHERE User='root';
INSERT INTO mysql.global_priv (Host,User,Priv) SELECT '127.0.0.1',User,Priv FROM mysql.global_priv WHERE User='root' AND Host='localhost' ON DUPLICATE KEY UPDATE Priv=VALUES(Priv);
"""
    command=[str(binaries/'mariadbd.exe'),'--no-defaults',f'--basedir={binaries.parent}',f'--datadir={data}',f'--tmpdir={work}']
    proc=subprocess.run([*command,'--bootstrap','--skip-networking','--skip-enable-named-pipe','--console'],
                        input=boot_sql.encode(),cwd=work,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW,timeout=45)
    assert proc.returncode==0
    (work/'client.ini').write_text(f'[client]\nprotocol=tcp\nhost=127.0.0.1\nport={port}\nuser=root\npassword={password}\n',encoding='ascii')
    log=work/'rehearsal.log'
    with log.open('wb') as err:
        process=subprocess.Popen([*command,'--bind-address=127.0.0.1',f'--port={port}','--named-pipe=OFF',
                                 '--skip-name-resolve','--event-scheduler=OFF','--local-infile=0',
                                 '--innodb-buffer-pool-size=64M','--console'],
                                cwd=work,stdout=err,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
    def interface():
        return pymysql.connect(host='127.0.0.1',port=port,user='root',password=password,autocommit=True,connect_timeout=3)
    def run_sql_file(file):
        with file.open('rb') as inp:
            out=subprocess.run([str(binaries/'mariadb.exe'),f'--defaults-file={work/"client.ini"}',
                                '--binary-mode','medilocker'],stdin=inp,capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW,timeout=90)
        if out.returncode:
            code=re.findall(rb'ERROR [0-9]+',out.stderr)
            raise RuntimeError(f'Script {file.name} error codes: {code[:3]}')
        return out.stdout
    def logical(output):
        with output.open('xb') as stream:
            out=subprocess.run([str(binaries/'mariadb-dump.exe'),f'--defaults-file={work/"client.ini"}',
                                '--single-transaction','--quick','--hex-blob','--order-by-primary','--skip-comments',
                                '--no-tablespaces','--skip-lock-tables','--skip-triggers','medilocker'],
                                stdout=stream,stderr=subprocess.DEVNULL,timeout=120,creationflags=subprocess.CREATE_NO_WINDOW)
        assert out.returncode==0
    try:
        deadline=time.monotonic()+40
        while True:
            try:
                conn=interface()
                break
            except pymysql.MySQLError:
                if time.monotonic()>deadline or process.poll() is not None: raise RuntimeError('Isolated rehearsal instance did not start')
                time.sleep(.3)
        with conn,conn.cursor() as cur:
            cur.execute('SELECT VERSION(),@@port,@@datadir,@@bind_address,@@innodb_force_recovery')
            version,port_result,data_result,addr,mode=cur.fetchone()
            assert version.startswith('11.4.14-MariaDB') and port_result==port and Path(data_result).resolve()==data and addr=='127.0.0.1' and mode==0
            cur.execute('CREATE DATABASE medilocker CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci')
            run_sql_file(source)
            conn.select_db('medilocker')
            cur.execute("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA='medilocker'")
            originals={row[0] for row in cur.fetchall()}
            if not originals:
                raise RuntimeError('Restored database has no tables')
            def counts():
                result={}
                for table in originals:
                    cur.execute('SELECT COUNT(*) FROM '+escape(table))
                    result[table]=cur.fetchone()[0]
                return result
            def ddl(tables):
                result={}
                for table in tables:
                    cur.execute('SHOW CREATE TABLE '+escape(table))
                    result[table]=cur.fetchone()[1]
                return result
            baseline=counts()
            baseline_fk=foreign_keys(cur)
            restored_ddl=ddl(originals)
            for table in originals:
                cur.execute('CHECK TABLE '+escape(table)+' EXTENDED')
                messages=cur.fetchall()
                if not any(row[-2:] == ('status','OK') for row in messages) or any(row[-2]=='error' for row in messages):
                    raise RuntimeError('Database table integrity check failed')
            before=work/'roundtrip.sql'
            logical(before)
            def normalize(path):
                groups=defaultdict(list)
                current=None
                with path.open('rb') as dump:
                    for raw in dump:
                        line=raw.rstrip(b'\r\n')
                        m=re.match(br'INSERT INTO \x60([a-zA-Z0-9_]+)\x60 VALUES(?: (.*))?$',line)
                        if m:
                            current=m.group(1).decode()
                            line=m.group(2) or b''
                        if current and line:
                            if line.endswith(b';'):
                                groups[current].append(line[:-1])
                                groups[current].append(b',')
                                current=None
                            else:
                                groups[current].append(line)
                return {t:hashlib.sha256(b''.join(parts)).hexdigest() for t,parts in groups.items()}
            if normalize(source)!=normalize(before):
                raise RuntimeError('Backup and restored row streams do not match')
            if definitions(source)!=restored_ddl:
                raise RuntimeError('Backup and restored table definitions do not match')
            print(f'Isolated restore passed: {len(originals)} tables, {sum(baseline.values())} rows, '
                  f'{len(baseline_fk)} foreign keys, {sum(baseline_fk.values())} orphan references.')
            return work
    finally:
        if process.poll() is None:
            subprocess.run([str(binaries/'mariadb-admin.exe'),f'--defaults-file={work/"client.ini"}','shutdown'],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,timeout=30)
            process.wait(timeout=30)
        (work/'client.ini').unlink(missing_ok=True)
        if process.poll() is not None and work.parent == private and work.name.startswith('backup-restore-'):
            log.replace(private / f'{work.name}.log')
            shutil.rmtree(work)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('dump', type=Path)
    parser.add_argument('--private', required=True, type=Path)
    parser.add_argument('--bin', required=True, type=Path)
    args = parser.parse_args()
    private = args.private.resolve(strict=True)
    binaries = args.bin.resolve(strict=True)
    dump = args.dump.resolve(strict=True)
    if not dump.is_relative_to(private):
        parser.error('The decrypted backup must be in the private verification directory')
    try:
        restore_and_check(dump)
    except (AssertionError, OSError, RuntimeError, subprocess.SubprocessError, pymysql.MySQLError) as error:
        print(f'Isolated restore failed ({type(error).__name__}).')
        raise SystemExit(1)

