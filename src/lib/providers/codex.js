// Use the native Quota command's Codex provider on both desktops.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {SignedOutError, UsageError} from '../usageClient.js';

const quota = GLib.find_program_in_path('quota') ?? GLib.find_program_in_path('quota-app');

export function canShowCodex() {
    const localCodex = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'codex']);
    return !!quota && (!!GLib.find_program_in_path('codex') ||
        GLib.file_test(localCodex, GLib.FileTest.IS_EXECUTABLE));
}

export class CodexProvider {
    usageUrl = 'https://chatgpt.com/codex/settings/usage';

    async fetch(cancellable) {
        const proc = Gio.Subprocess.new([quota, 'status', '--codex', '--json'],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
        const stdout = await new Promise((resolve, reject) => {
            proc.communicate_utf8_async(null, cancellable, (p, res) => {
                try {
                    const [, output] = p.communicate_utf8_finish(res);
                    if (!p.get_successful())
                        throw new UsageError('Could not check Codex usage');
                    resolve(output);
                } catch (error) {
                    reject(error);
                }
            });
        });
        const {result, data} = JSON.parse(stdout);
        if (result === 'signed-out')
            throw new SignedOutError(data);
        if (result !== 'ok')
            throw new UsageError(data);
        const windows = data.windows.map(w => ({
            key: w.key,
            role: w.role,
            label: w.label,
            utilization: w.utilization,
            resetsAt: w.resets_at == null ? null : new Date(w.resets_at * 1000).toISOString(),
            totalSeconds: w.total_seconds,
        }));
        return {
            tier: data.plan ? {label: data.plan} : null,
            windows,
            lines: windows.length ? [] : [{text: 'No limits reported'}],
        };
    }

    quickTier() {
        return null;
    }

    destroy() {}
}
