# The exchange of a machine agent with ERP: dot-sourced by ob019-bridge.ps1 (and through it by ob019-writer.ps1) and
# ob099-agent.ps1. Functions only. Same runtime as the bridge: Windows 7, PowerShell 2.0 on CLR 2.0, ASCII file.
#
# Two forms, -Channel of the agent:
#   signed (default) - the request carries an HMAC-SHA256 made with the SHA-256 of the token, never the token itself;
#     the answer must carry ERP's HMAC over THIS request's nonce, the path, the status and the body. Anything else
#     (no signature, a wrong one, an answer to another request) counts as no answer: code 0, empty text, nothing runs.
#     There is no silent way back to the token form: it is chosen by the person who installs the agent.
#   token - "Authorization: Bearer <token>", the answer is taken as it is: only for an ERP server older than the
#     signed form.
# The wire format is described in backend/app/workflows/machine_channel.py; both sides keep one test vector.
#
# The clock of the machine PC may be wrong (the E-stop of OB.019 powers the PC off): every signed answer brings ERP's
# time, and a request refused because of the clock is sent once more by it.
$script:ChannelProtocol = 'erp-machine-1'
$script:ChannelClock = 0L          # ERP's time minus this PC's, seconds
$script:ChannelClockSlack = 5
$script:ChannelWarnEverySec = 60
$script:ChannelNextWarning = [datetime]::MinValue

function ConvertTo-Hex([byte[]]$Bytes) { return ([BitConverter]::ToString($Bytes)).Replace('-', '').ToLowerInvariant() }

function Get-Sha256([byte[]]$Bytes) {
    $sha = New-Object System.Security.Cryptography.SHA256Managed
    try { return ,$sha.ComputeHash($Bytes) } finally { $sha.Clear() }
}

function Get-ChannelMac([byte[]]$Key, [string[]]$Lines) {
    $text = (@($script:ChannelProtocol) + $Lines) -join "`n"
    $hmac = New-Object System.Security.Cryptography.HMACSHA256 (,$Key)
    try { return (ConvertTo-Hex $hmac.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))) } finally { $hmac.Clear() }
}

function Get-ChannelKey([string]$Token) { return ,(Get-Sha256 ([Text.Encoding]::UTF8.GetBytes($Token))) }

function New-ChannelNonce {
    $bytes = New-Object 'byte[]' 16
    (New-Object System.Security.Cryptography.RNGCryptoServiceProvider).GetBytes($bytes)
    return (ConvertTo-Hex $bytes)
}

function Get-PcUnixTime {
    $epoch = New-Object DateTime (1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)
    return [long][math]::Floor(([DateTime]::UtcNow - $epoch).TotalSeconds)
}

function Get-ChannelAuthorization([byte[]]$Key, [string]$Path, [byte[]]$Body, [long]$Time, [string]$Nonce) {
    $id = (Get-ChannelMac $Key @('key-id')).Substring(0, 32)
    $mac = Get-ChannelMac $Key @('request', 'POST', $Path, [string]$Time, $Nonce, (ConvertTo-Hex (Get-Sha256 $Body)))
    return 'ERP-HMAC-SHA256 ' + $id + '.' + $Time + '.' + $Nonce + '.' + $mac
}

# ERP's time from a rightly signed answer to the request $Nonce, -1 for any other answer.
function Get-SignedTime([byte[]]$Key, [string]$Path, [string]$Nonce, $Answer) {
    if (-not ([string]$Answer['signature'] -match '^(\d{1,12})\.([0-9a-f]{64})$')) { return -1L }
    $time = $Matches[1]; $mac = $Matches[2]
    $right = Get-ChannelMac $Key @('answer', $Path, $Nonce, [string][int]$Answer['code'], $time, (ConvertTo-Hex (Get-Sha256 ([byte[]]$Answer['body']))))
    if ($mac -cne $right) { return -1L }
    return [long]$time
}

function Read-AllBytes($Stream) {
    $memory = New-Object IO.MemoryStream
    $buffer = New-Object 'byte[]' 8192
    while (($count = $Stream.Read($buffer, 0, $buffer.Length)) -gt 0) { $memory.Write($buffer, 0, $count) }
    return ,$memory.ToArray()
}

# One POST -> @{ code; body = bytes; signature }. Throws when there is no HTTP answer at all.
function Invoke-ChannelPost([string]$Url, [byte[]]$Body, [string]$Authorization, [int]$TimeoutMs) {
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.Method = 'POST'; $request.ContentType = 'application/json; charset=utf-8'; $request.Timeout = $TimeoutMs
    $request.Headers.Add('Authorization', $Authorization)
    $request.ContentLength = $Body.Length
    try {
        $stream = $request.GetRequestStream(); $stream.Write($Body, 0, $Body.Length); $stream.Close()
        $response = $request.GetResponse()
    } catch {
        # PowerShell wraps the WebException of a method call; the answer of a refusal (4xx, 5xx) is inside.
        $failure = $_.Exception
        while ($failure -and -not ($failure -is [System.Net.WebException])) { $failure = $failure.InnerException }
        if (-not $failure -or -not $failure.Response) { throw }
        $response = $failure.Response
    }
    try {
        return @{ code = [int]$response.StatusCode; body = (Read-AllBytes $response.GetResponseStream()); signature = [string]$response.Headers['X-ERP-Answer'] }
    } finally { $response.Close() }
}

# Send $Body to ERP in the form $Channel -> @{ code; text; error }; code 0 = no answer, or none that ERP signed.
# `error` is a line for the agent's log ('' - nothing to say). Never throws.
function Send-ErpRequest([string]$ServerUrl, [string]$Path, [string]$Body, [string]$Token, [string]$Channel, [int]$TimeoutMs = 5000) {
    try {
        $url = $ServerUrl.TrimEnd('/') + $Path
        $bytes = [Text.Encoding]::UTF8.GetBytes($Body)
        if ($Channel -eq 'token') {
            $answer = Invoke-ChannelPost $url $bytes ('Bearer ' + $Token) $TimeoutMs
        } else {
            $key = Get-ChannelKey $Token
            for ($attempt = 1; $attempt -le 2; $attempt++) {
                $nonce = New-ChannelNonce
                $answer = Invoke-ChannelPost $url $bytes (Get-ChannelAuthorization $key $Path $bytes ((Get-PcUnixTime) + $script:ChannelClock) $nonce) $TimeoutMs
                $time = Get-SignedTime $key $Path $nonce $answer
                if ($time -lt 0) {
                    $text = ''
                    if ((Get-Date) -ge $script:ChannelNextWarning) {
                        $script:ChannelNextWarning = (Get-Date).AddSeconds($script:ChannelWarnEverySec)
                        $text = 'ERP answer not used: no valid signature (HTTP ' + $answer['code'] + ' ' + $Path + '); the token is unknown to ERP, or the server is older than the signed exchange'
                    }
                    return @{ code = 0; text = ''; error = $text }
                }
                $before = $script:ChannelClock
                $script:ChannelClock = $time - (Get-PcUnixTime)
                if ($answer['code'] -ne 401 -or [math]::Abs($script:ChannelClock - $before) -le $script:ChannelClockSlack) { break }
            }
        }
        $text = [Text.Encoding]::UTF8.GetString([byte[]]$answer['body'])
        $failed = ''
        if ($answer['code'] -ge 400) { $failed = 'ERP ' + $answer['code'] + ' ' + $Path + ' ' + $text }
        return @{ code = $answer['code']; text = $text; error = $failed }
    } catch {
        return @{ code = 0; text = ''; error = ('ERP unreachable: ' + $_.Exception.Message) }
    }
}
