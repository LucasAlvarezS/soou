// Los pocos built-ins de Node que usa el worker: corre en Node, pero el plugin no trae @types/node.
declare module 'node:child_process' {
  export function execFile(
    file: string,
    args: readonly string[],
    options: {
      cwd?: string
      timeout?: number
      maxBuffer?: number
      windowsHide?: boolean
      env?: Record<string, string | undefined>
    },
    callback: (error: (Error & { code?: string | number }) | null, stdout: string, stderr: string) => void
  ): unknown
}

declare module 'node:fs' {
  export function existsSync(path: string): boolean
}

declare module 'node:path' {
  export function join(...parts: string[]): string
  export function dirname(path: string): string
}

declare const process: {
  readonly env: Record<string, string | undefined>
  readonly execPath: string
  readonly platform: string
}
