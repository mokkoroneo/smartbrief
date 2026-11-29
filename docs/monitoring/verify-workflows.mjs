import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { patchWorkflow, senderWorkflow, checkSecretUrls } from './prepare-workflows.mjs';

const senderId = 'MonitoringSenderTest';
const read = 'SQL一式バックアップ';
const upload = 'DB3種＋ワークフローJSONのバックアップ';
const select = '最新だけ対象';
const target = 'Get Target Novel';
const split = '10000字に分割';
const update = 'Update MySQL';
const errorUpdate = 'Error判定時';
const fake = (name, type, settings = {}) => ({
    name, type: 'n8n-nodes-base.' + type, parameters: {}, ...settings,
});
const links = (...names) => names.map(name => ({ node: name, type: 'main', index: 0 }));
const get = (workflow, name) => workflow.nodes.find(node => node.name === name);
const next = (workflow, name, branch = 0) =>
    workflow.connections[name].main[branch].map(connection => connection.node);
const run = (n8nNode, input, extras = {}, helpers = {}) => {
    const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
    const getItems = { first: () => input[0], all: () => input };
    return new AsyncFunction('$input', ...Object.keys(extras), n8nNode.parameters.jsCode)
        .call({ helpers }, getItems, ...Object.values(extras));
};

const backup = patchWorkflow({
    id: 'ytghWPsO4Q6h72Lg', name: 'AutoBuckup by google drive',
    nodes: [fake(read, 'readWriteFile', { parameters: { fileSelector: '/backups/all_databases_backup_*.zip' } }),
        fake(select, 'limit'),
        fake(upload, 'googleDrive', { credentials: { googleDriveOAuth2Api: { id: 'fixture' } } }),
        fake('Discord', 'discord')],
    connections: {
        [read]: { main: [links(select)] }, [select]: { main: [links(upload)] },
        [upload]: { main: [links('Discord')] },
    },
}, senderId);
const summary = patchWorkflow({
    id: '3tyjY3hkIuAeuxzi', name: '要約自動作成A',
    nodes: [fake(target, 'mySql', { parameters: { query: 'test query unchanged' } }),
        fake(split, 'code'), fake(update, 'mySql'), fake(errorUpdate, 'mySql')],
    connections: { [target]: { main: [links(split)] } },
}, senderId);
const errors = patchWorkflow({
    id: 'FdgRGRdbTJ8V0pjC', name: 'Bug Report',
    nodes: [fake('Error Trigger', 'errorTrigger'), fake('If', 'if'), fake('Discord', 'discord')],
    connections: { 'Error Trigger': { main: [links('If')] }, If: { main: [links('Discord')] } },
}, senderId);
const sender = senderWorkflow();
assert.equal(get(backup, read).alwaysOutputData, true);
assert.equal(get(backup, read).parameters.fileSelector, '/backups/all_databases_backup_*.zip');
assert.deepEqual(next(backup, '当日分がある', 1), ['バックアップ失敗 ping']);
assert.deepEqual(next(backup, 'Drive 検証成功'), ['バックアップ成功 ping', '既存 Discord 入力']);
assert.deepEqual(next(backup, 'Drive 検証成功', 1), ['バックアップ失敗 ping']);
assert.equal(get(summary, target).parameters.query, 'test query unchanged');
assert.equal(get(summary, target).alwaysOutputData, true);
assert.deepEqual(next(summary, target), ['要約対象がある']);
assert.equal(get(summary, '要約対象がある').parameters.conditions.conditions[0].leftValue,
    '={{ $json.work_id != null }}');
assert.deepEqual(next(summary, '要約対象がある'), [split]);
assert.deepEqual(next(summary, '要約対象がある', 1), ['要約完了 ping']);
assert.deepEqual(next(summary, update), ['要約完了 ping']);
assert.deepEqual(next(summary, errorUpdate), ['要約失敗 ping']);
assert.equal(get(summary, '要約完了 ping').executeOnce, true);
assert.deepEqual(next(errors, 'Error Trigger'), ['監視するワークフローを判定', 'If']);
assert.deepEqual(next(errors, 'If'), ['Discord']);
assert.equal(sender.settings.saveDataSuccessExecution, 'none');
assert.equal(sender.settings.saveDataErrorExecution, 'none');
assert.equal(sender.settings.saveManualExecutions, false);
assert.equal(sender.settings.saveExecutionProgress, false);
[backup, summary, errors, sender].forEach(checkSecretUrls);

const validateLocal = get(backup, '当日の zip とサイズを確認');
const date = { setZone: zone => {
    assert.equal(zone, 'Asia/Tokyo');
    return { toFormat: () => '20261128' };
} };
const archiveName = (dateText, time) => 'all_databases_backup_' + dateText + '_' + time + '.zip';
const zip = (dateText, time, size) => ({
    json: {}, binary: { data: { id: String(size), fileName: archiveName(dateText, time) } },
});
const localHelpers = { getBinaryMetadata: async id => ({ fileSize: Number(id) }) };
const exampleDay = { setZone: () => ({ toFormat: () => '20261127' }) };
const exampleZip = zip('20261127', '020001', 7000);
assert.equal(exampleZip.binary.data.fileName, 'all_databases_backup_20261127_020001.zip');
assert.equal((await run(validateLocal, [exampleZip], { $now: exampleDay }, localHelpers))[0].json.backupBytes, 7000);
const prefixedZip = zip('20261128', '020001', 5);
prefixedZip.binary.data.fileName = '20261128_backup_' + prefixedZip.binary.data.fileName;
for (const inputs of [
    [{ json: {} }],
    [zip('20261127', '020001', 5)],
    [zip('20261128', '020001', 0)],
    [prefixedZip],
]) {
    assert.equal((await run(validateLocal, inputs, { $now: date }, localHelpers))[0].json.backupBytes, 0);
}
const [picked] = await run(validateLocal, [
    zip('20261127', '020001', 100),
    zip('20261128', '020001', 5000),
    zip('20261128', '020100', 9000),
], { $now: date }, localHelpers);
assert.equal(picked.json.backupBytes, 9000);
assert.equal(picked.pairedItem.item, 2);

const remoteContext = { $: name => ({ first: () => ({
    json: name === select ? { backupBytes: 9000 } : { id: 'driveFixture' },
}) }) };
const validateDrive = get(backup, 'Drive のサイズを照合');
for (const [remote, expected] of [
    [{ id: 'driveFixture', size: '9000', trashed: false }, true],
    [{ id: 'driveFixture', size: '8999', trashed: false }, false],
    [{ id: 'driveFixture', size: '9000', trashed: true }, false],
    [{ id: 'other', size: '9000', trashed: false }, false],
    [{ id: 'driveFixture', trashed: false }, false],
]) {
    assert.equal((await run(validateDrive, [{ json: remote }], remoteContext))[0].json.verified, expected);
}

const routeError = get(errors, '監視するワークフローを判定');
for (const [id, node, expected] of [
    [backup.id, upload, 'backup'],
    [backup.id, 'Discord', undefined],
    [summary.id, update, 'summary'],
    ['otherWorkflow', update, undefined],
]) {
    const route = await run(routeError, [{ json: { workflow: { id }, execution: { lastNodeExecuted: node } } }]);
    assert.equal(route[0]?.json.check, expected);
}

const sent = [];
const scheme = 'https://test.invalid/';
const environment = {
    SB_HB_BACKUP_URL: scheme + 'test-backup',
    SB_HB_SUMMARY_A_URL: scheme + 'test-summary',
};
for (const [check, signal] of [['backup', 'ok'], ['summary', 'fail']]) {
    assert.deepEqual(await run(get(sender, '送信'), [{ json: { check, signal } }], { $env: environment }, {
        httpRequest: async params => sent.push(params),
    }), [{ json: { delivered: true } }]);
}
assert.deepEqual(sent.map(request => [request.method, request.url]), [
    ['GET', scheme + 'test-backup'], ['GET', scheme + 'test-summary/fail'],
]);
await assert.rejects(run(get(sender, '送信'), [{ json: { check: 'backup', signal: 'ok' } }],
    { $env: environment }, { httpRequest: async () => { throw new Error(environment.SB_HB_BACKUP_URL); } }),
{ message: 'Monitoring delivery failed' });
console.log('PASS workflow graph, archive selection, exact size, error routing, delivery and URL redaction');

if (process.argv[2]) {
    const directory = process.argv[2];
    mkdirSync(directory, { recursive: true });
    sender.id = senderId;
    // The isolated CLI fixture uses a local HTTP receiver. This copy is for tests only.
    get(sender, '送信').parameters.jsCode = get(sender, '送信').parameters.jsCode
        .replace("startsWith('https://')", "startsWith('http://127.0.0.1:18765/')");
    const trigger = {
        ...fake('Manual fixture', 'manualTrigger'), id: 'manual', position: [0, 0], typeVersion: 1,
    };
    const cases = [
        ['FixtureBackupOk', get(backup, 'バックアップ成功 ping')],
        ['FixtureSummaryFail', get(summary, '要約失敗 ping')],
        ['FixtureSendError', get(backup, 'バックアップ失敗 ping')],
    ];
    const parents = cases.map(([id, originalCall]) => {
        const call = structuredClone(originalCall);
        call.parameters.options.waitForSubWorkflow = true;
        call.onError = 'stopWorkflow';
        return {
            id, name: id, nodes: [trigger, call],
            connections: { [trigger.name]: { main: [links(call.name)] } },
            settings: { executionOrder: 'v1' },
        };
    });
    const fixtureEmptyTarget = {
        ...fake(target, 'code'), id: 'empty-target', typeVersion: 2, position: [224, 0],
        parameters: { jsCode: 'return [];' }, alwaysOutputData: true,
    };
    const fixtureSplit = {
        ...fake(split, 'code'), id: 'must-not-split', typeVersion: 2, position: [672, -96],
        parameters: { jsCode: 'throw new Error("Empty item reached the split node");' },
    };
    const fixturePing = structuredClone(get(summary, '要約完了 ping'));
    fixturePing.parameters.options.waitForSubWorkflow = true;
    fixturePing.onError = 'stopWorkflow';
    const emptySummary = {
        id: 'FixtureSummaryEmpty', name: 'FixtureSummaryEmpty',
        nodes: [trigger, fixtureEmptyTarget, get(summary, '要約対象がある'), fixtureSplit, fixturePing],
        connections: {
            [trigger.name]: { main: [links(target)] },
            [target]: summary.connections[target],
            '要約対象がある': summary.connections['要約対象がある'],
        },
        settings: { executionOrder: 'v1' },
    };
    const today = new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Asia/Tokyo', year: 'numeric', month: '2-digit', day: '2-digit',
    }).format(new Date()).replaceAll('-', '');
    mkdirSync(join(directory, 'archives'), { recursive: true });
    writeFileSync(join(directory, 'archives', archiveName(today, '020001')), Buffer.alloc(257));
    writeFileSync(join(directory, 'archives', archiveName(today, '020100')), Buffer.alloc(0));
    writeFileSync(join(directory, 'archives', archiveName('20000101', '020001')), Buffer.alloc(511));
    const archives = [
        ['FixtureTodayArchive', 'all_databases_backup_*.zip', 257],
        ['FixtureMissingArchive', 'missing-*.zip', 0],
        ['FixtureOldArchive', '*20000101*.zip', 0],
        ['FixtureZeroByteArchive', '*020100.zip', 0],
    ].map(([id, glob, expected]) => {
        const input = {
            ...fake(read, 'readWriteFile'), id: 'file-read', typeVersion: 1, position: [220, 0],
            parameters: { fileSelector: '/fixture/archives/' + glob, options: {} }, alwaysOutputData: true,
        };
        const verify = {
            ...fake('Verify bytes', 'code'), id: 'verify-bytes', typeVersion: 2, position: [650, 0],
            parameters: { jsCode: 'if ($input.first().json.backupBytes !== ' + expected
                + ') throw new Error("Unexpected archive size"); return [{ json: { archiveVerified: true } }];' },
        };
        return {
            id, name: id, nodes: [trigger, input, validateLocal, verify],
            connections: {
                [trigger.name]: { main: [links(read)] },
                [read]: { main: [links(validateLocal.name)] },
                [validateLocal.name]: { main: [links(verify.name)] },
            },
            settings: { executionOrder: 'v1' },
        };
    });
    writeFileSync(join(directory, 'fixtures.json'),
        JSON.stringify([sender, ...parents, emptySummary, ...archives], null, 2));
}
