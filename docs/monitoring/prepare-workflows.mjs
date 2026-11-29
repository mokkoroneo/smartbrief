import { randomUUID } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const ids = {
    backup: 'ytghWPsO4Q6h72Lg',
    summary: '3tyjY3hkIuAeuxzi',
    errors: 'FdgRGRdbTJ8V0pjC',
};
const upload = 'DB3種＋ワークフローJSONのバックアップ';
const localCheck = '当日の zip とサイズを確認';
const driveRead = 'Drive 上のファイルを確認';
const driveCheck = 'Drive のサイズを照合';

const send = String.raw`
const { check, signal } = $input.first().json;
if (check !== 'backup' && check !== 'summary') throw new Error('Invalid monitoring route');
if (signal !== 'ok' && signal !== 'fail') throw new Error('Invalid monitoring signal');
const url = check === 'backup' ? $env.SB_HB_BACKUP_URL : $env.SB_HB_SUMMARY_A_URL;

if (typeof url !== 'string' || !url.startsWith('https://')) {
    throw new Error('Monitoring destination is missing or invalid');
}

try {
    await this.helpers.httpRequest({
        method: 'GET',
        url: signal === 'fail' ? url.replace(/\/+$/, '') + '/fail' : url,
        timeout: 8000,
        disableFollowRedirect: true,
    });
} catch {
    throw new Error('Monitoring delivery failed');
}
return [{ json: { delivered: true } }];
`.trim();

const validateLocal = String.raw`
const today = $now.setZone('Asia/Tokyo').toFormat('yyyyMMdd');
const pattern = /^all_databases_backup_(\d{8})_(?:[01]\d|2[0-3])[0-5]\d[0-5]\d\.zip$/i;
const candidates = $input.all().map((item, index) => ({ item, index }))
    .filter(({ item }) => {
        const match = pattern.exec(item.binary?.data?.fileName ?? '');
        return match && match[1] === today;
    })
    .sort((a, b) => b.item.binary.data.fileName.localeCompare(a.item.binary.data.fileName));

for (const { item, index } of candidates) {
    const binary = item.binary.data;
    const size = binary.id
        ? (await this.helpers.getBinaryMetadata(binary.id)).fileSize
        : (await this.helpers.getBinaryDataBuffer(index, 'data')).length;
    const backupBytes = Number(size);
    if (Number.isSafeInteger(backupBytes) && backupBytes > 0) {
        return [{ ...item, json: { ...item.json, backupBytes }, pairedItem: { item: index } }];
    }
}
return [{ json: { backupBytes: 0 } }];
`.trim();

const validateDrive = String.raw`
const remote = $input.first().json;
const local = $('最新だけ対象').first().json;
const result = $('DB3種＋ワークフローJSONのバックアップ').first().json;
const remoteBytes = Number(remote.size);
const verified = typeof result.id === 'string' && result.id !== ''
    && result.id === remote.id && remote.trashed === false
    && Number.isSafeInteger(remoteBytes) && remoteBytes > 0
    && remoteBytes === local.backupBytes;
return [{ json: { verified } }];
`.trim();

function node(name, type, typeVersion, position, parameters, settings = {}) {
    return {
        id: randomUUID(), name, type: 'n8n-nodes-base.' + type, typeVersion, position, parameters, ...settings,
    };
}

function code(name, position, jsCode, settings) {
    return node(name, 'code', 2, position, { mode: 'runOnceForAllItems', jsCode }, settings);
}

function condition(name, position, value) {
    return node(name, 'if', 2.2, position, {
        conditions: {
            options: { caseSensitive: true, typeValidation: 'strict', version: 2 },
            conditions: [{
                id: randomUUID(), leftValue: value, rightValue: '',
                operator: { type: 'boolean', operation: 'true', singleValue: true },
            }],
            combinator: 'and',
        },
        options: {},
    });
}

function connect(workflow, source, branches) {
    workflow.connections[source] = {
        main: branches.map(branch => branch.map(name => ({ node: name, type: 'main', index: 0 }))),
    };
}

function requireNode(workflow, name, type) {
    const found = workflow.nodes.find(candidate => candidate.name === name);
    if (found?.type !== 'n8n-nodes-base.' + type) {
        throw new Error('Unexpected node in ' + workflow.name + ': ' + name);
    }
    return found;
}

function requireNext(workflow, source, expected = []) {
    const branches = workflow.connections[source]?.main ?? [];
    const destinations = branches.flat().map(edge => edge?.node);
    if (destinations.length !== expected.length
        || destinations.some((destination, index) => destination !== expected[index])) {
        throw new Error('Unexpected connection in ' + workflow.name + ': ' + source);
    }
}

function add(workflow, added) {
    if (workflow.nodes.some(item => item.name === added.name)) {
        throw new Error('Node already exists in ' + workflow.name + ': ' + added.name);
    }
    workflow.nodes.push(added);
}

function call(workflow, name, position, senderId, check, signal) {
    add(workflow, node(name, 'executeWorkflow', 1.3, position, {
        source: 'database',
        workflowId: { __rl: true, value: senderId, mode: 'id' },
        workflowInputs: {
            mappingMode: 'defineBelow',
            value: { check, signal },
            matchingColumns: [],
            schema: ['check', 'signal'].map(id => ({
                id, displayName: id, type: 'string', canBeUsedToMatch: true, defaultMatch: false,
                required: false, display: true, removed: false,
            })),
            attemptToConvertTypes: false,
            convertFieldsToString: false,
        },
        mode: 'once',
        options: { waitForSubWorkflow: false },
    }, { executeOnce: true, onError: 'continueRegularOutput' }));
}

export function senderWorkflow() {
    const workflow = {
        name: '監視 ping 送信',
        nodes: [
            node('監視要求', 'executeWorkflowTrigger', 1.1, [0, 0], {
                inputSource: 'workflowInputs',
                workflowInputs: { values: ['check', 'signal'].map(name => ({ name, type: 'string' })) },
            }),
            code('送信', [224, 0], send, { executeOnce: true }),
        ],
        connections: {},
        settings: {
            executionOrder: 'v1', callerPolicy: 'workflowsFromSameOwner',
            saveDataErrorExecution: 'none', saveDataSuccessExecution: 'none',
            saveManualExecutions: false, saveExecutionProgress: false,
        },
    };
    connect(workflow, '監視要求', [['送信']]);
    return workflow;
}

function patchBackup(workflow, senderId) {
    const read = requireNode(workflow, 'SQL一式バックアップ', 'readWriteFile');
    const select = requireNode(workflow, '最新だけ対象', 'limit');
    const drive = requireNode(workflow, upload, 'googleDrive');
    const discord = requireNode(workflow, 'Discord', 'discord');
    if (!drive.credentials?.googleDriveOAuth2Api) throw new Error('Drive OAuth credential reference missing');
    requireNext(workflow, read.name, [select.name]);
    requireNext(workflow, select.name, [drive.name]);
    requireNext(workflow, drive.name, [discord.name]);

    const selector = read.parameters.fileSelector;
    const localGlob = 'all_databases_backup_*.zip';
    const legacyGlob = '*_backup_all_databases_backup_*.zip';
    const matchesSource = glob => selector === glob || selector?.endsWith('/' + glob)
        || selector?.endsWith('\\' + glob);
    if (typeof selector !== 'string' || selector.startsWith('=')
        || (!matchesSource(legacyGlob) && !matchesSource(localGlob))) {
        throw new Error('Unexpected backup file selector');
    }
    if (matchesSource(legacyGlob)) {
        read.parameters.fileSelector = selector.slice(0, -legacyGlob.length) + localGlob;
    }
    read.alwaysOutputData = true;
    select.position = [816, -80];
    drive.position = [1040, -80];
    discord.position = [2384, 32];
    add(workflow, code(localCheck, [400, 0], validateLocal));
    add(workflow, condition('当日分がある', [608, 0], '={{ $json.backupBytes > 0 }}'));
    add(workflow, node(driveRead, 'httpRequest', 4.3, [1264, -80], {
        url: '={{ "https://www.googleapis.com/drive/v3/files/" + encodeURIComponent($json.id) }}',
        authentication: 'predefinedCredentialType',
        nodeCredentialType: 'googleDriveOAuth2Api',
        sendQuery: true,
        queryParameters: { parameters: [{ name: 'fields', value: 'id,size,trashed' },
            { name: 'supportsAllDrives', value: 'true' }] },
        options: { timeout: 10000 },
    }, { credentials: { googleDriveOAuth2Api: drive.credentials.googleDriveOAuth2Api } }));
    add(workflow, code(driveCheck, [1488, -80], validateDrive));
    add(workflow, condition('Drive 検証成功', [1712, -80], '={{ $json.verified === true }}'));
    add(workflow, code('既存 Discord 入力', [2160, 32],
        'return [{ json: $(' + JSON.stringify(upload) + ').first().json }];'));
    call(workflow, 'バックアップ成功 ping', [2160, -240], senderId, 'backup', 'ok');
    call(workflow, 'バックアップ失敗 ping', [2160, 240], senderId, 'backup', 'fail');

    connect(workflow, read.name, [[localCheck]]);
    connect(workflow, localCheck, [['当日分がある']]);
    connect(workflow, '当日分がある', [[select.name], ['バックアップ失敗 ping']]);
    connect(workflow, upload, [[driveRead]]);
    connect(workflow, driveRead, [[driveCheck]]);
    connect(workflow, driveCheck, [['Drive 検証成功']]);
    connect(workflow, 'Drive 検証成功', [
        ['バックアップ成功 ping', '既存 Discord 入力'], ['バックアップ失敗 ping'],
    ]);
    connect(workflow, '既存 Discord 入力', [[discord.name]]);
}

function patchSummary(workflow, senderId) {
    const target = requireNode(workflow, 'Get Target Novel', 'mySql');
    const split = requireNode(workflow, '10000字に分割', 'code');
    const updated = requireNode(workflow, 'Update MySQL', 'mySql');
    const failed = requireNode(workflow, 'Error判定時', 'mySql');
    requireNext(workflow, target.name, [split.name]);
    requireNext(workflow, updated.name);
    requireNext(workflow, failed.name);

    target.alwaysOutputData = true;
    updated.alwaysOutputData = true;
    failed.alwaysOutputData = true;
    add(workflow, condition('要約対象がある', [368, -416], '={{ $json.work_id != null }}'));
    call(workflow, '要約完了 ping', [3584, -240], senderId, 'summary', 'ok');
    call(workflow, '要約失敗 ping', [3584, 64], senderId, 'summary', 'fail');

    connect(workflow, target.name, [['要約対象がある']]);
    connect(workflow, '要約対象がある', [[split.name], ['要約完了 ping']]);
    connect(workflow, updated.name, [['要約完了 ping']]);
    connect(workflow, failed.name, [['要約失敗 ping']]);
}

function patchErrors(workflow, senderId) {
    const trigger = requireNode(workflow, 'Error Trigger', 'errorTrigger');
    const selectRoute = String.raw`
const event = $input.first().json;
const source = event.workflow?.id;
const node = event.execution?.lastNodeExecuted
    ?? event.execution?.error?.node?.name ?? event.trigger?.error?.node?.name;
if (source === 'ytghWPsO4Q6h72Lg' && node !== 'Discord') {
    return [{ json: { check: 'backup' } }];
}
if (source === '3tyjY3hkIuAeuxzi') return [{ json: { check: 'summary' } }];
return [];
`.trim();
    const original = workflow.connections[trigger.name]?.main?.[0];
    if (!original?.length) throw new Error('Existing Bug Report path missing');
    add(workflow, code('監視するワークフローを判定', [224, -256], selectRoute));
    call(workflow, '監視エラー ping', [480, -256], senderId, '={{ $json.check }}', 'fail');
    original.unshift({ node: '監視するワークフローを判定', type: 'main', index: 0 });
    connect(workflow, '監視するワークフローを判定', [['監視エラー ping']]);
}

export function patchWorkflow(workflow, senderId) {
    const output = structuredClone(workflow);
    if (output.id === ids.backup) patchBackup(output, senderId);
    else if (output.id === ids.summary) patchSummary(output, senderId);
    else if (output.id === ids.errors) patchErrors(output, senderId);
    else throw new Error('Unexpected workflow ID');
    return output;
}

export function checkSecretUrls(document) {
    const encoded = JSON.stringify(document);
    const heartbeat = /https?:\/\/[^"\\\s]+\/(?:api\/v1\/heartbeat|heartbeat)\/[A-Za-z0-9_-]{8,}/i;
    const webhook = /https?:\/\/(?:[a-z]+\.)?discord(?:app)?\.com\/api(?:\/v\d+)?\/webhooks\/[0-9]+\/[A-Za-z0-9_-]+/i;
    if (heartbeat.test(encoded) || webhook.test(encoded)) {
        throw new Error('Workflow contains a literal monitoring URL');
    }
}

function writeJson(directory, name, document) {
    checkSecretUrls(document);
    mkdirSync(directory, { recursive: true });
    writeFileSync(join(directory, name), JSON.stringify(document, null, 2) + '\n', { flag: 'wx' });
}

function main([action, directory, senderId, ...exports]) {
    if (action === 'sender' && directory && !senderId) {
        writeJson(directory, 'monitoring-ping.json', senderWorkflow());
    } else if (action === 'patch' && directory && senderId && exports.length === 3) {
        const workflows = exports.flatMap(file => JSON.parse(readFileSync(file, 'utf8')));
        if (new Set(workflows.map(workflow => workflow.id)).size !== 3 || workflows.length !== 3) {
            throw new Error('Provide exactly one current export of each workflow');
        }
        const updated = workflows.map(workflow => {
            checkSecretUrls(workflow);
            return patchWorkflow(workflow, senderId);
        });
        for (const workflow of updated) writeJson(directory, workflow.id + '.json', workflow);
    } else {
        throw new Error('Usage: sender <dir> | patch <dir> <sender-id> <backup.json> <summary.json> <errors.json>');
    }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
    try {
        main(process.argv.slice(2));
    } catch (error) {
        process.stderr.write(error instanceof SyntaxError ? 'Invalid workflow JSON\n' : error.message + '\n');
        process.exitCode = 1;
    }
}
