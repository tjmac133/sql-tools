export function downloadTextFile(filename: string, content: string, mimeType = 'text/plain;charset=utf-8'): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export function pickSqlFile(): Promise<{ filename: string; content: string } | null> {
  return new Promise((resolve) => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.sql,.txt';
    input.onchange = async () => {
      const file = input.files?.[0];
      if (!file) return resolve(null);
      const text = await file.text();
      resolve({ filename: file.name, content: text });
    };
    input.oncancel = () => resolve(null);
    input.click();
  });
}

export function sqlLiteral(val: unknown): string {
  if (val === null || val === undefined) return 'NULL';
  if (typeof val === 'number') return String(val);
  if (typeof val === 'boolean') return val ? '1' : '0';
  return `'${String(val).replace(/'/g, "''")}'`;
}

export function quoteSqlIdent(name: string, dbType?: string): string {
  const parts = name.split('.');
  if (dbType === 'mysql' || dbType === 'mariadb' || dbType === 'doris') {
    return parts.map((p) => `\`${p.replace(/`/g, '``')}\``).join('.');
  }
  if (dbType === 'mssql') {
    return parts.map((p) => `[${p.replace(/\]/g, ']]')}]`).join('.');
  }
  return parts.map((p) => `"${p.replace(/"/g, '""')}"`).join('.');
}
