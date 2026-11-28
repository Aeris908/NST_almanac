# Local wiki viewer. Reads OWNER_ID and COMMUNITY_TOKEN from .env
# and proxies pages.get so the token never reaches the browser.
param(
    [int]$Port = 8080
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Web.Extensions

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Public = Join-Path $Root "public"

function Read-EnvFile([string]$Path) {
    $map = @{}
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        $trimmed = $line.Trim()
        if ($trimmed.Length -eq 0 -or $trimmed.StartsWith("#")) { continue }
        $eq = $trimmed.IndexOf("=")
        if ($eq -lt 1) { continue }
        $map[$trimmed.Substring(0, $eq).Trim()] = $trimmed.Substring($eq + 1).Trim()
    }
    return $map
}

function ConvertTo-JsonText($Value) {
    $serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer
    $serializer.MaxJsonLength = [int]::MaxValue
    $serializer.RecursionLimit = 8
    return $serializer.Serialize($Value)
}

function New-Dict {
    return New-Object "System.Collections.Generic.Dictionary[string,object]"
}

function Send-Bytes($Response, [int]$Status, [string]$ContentType, [byte[]]$Bytes) {
    $Response.StatusCode = $Status
    $Response.ContentType = $ContentType
    $Response.Headers["Cache-Control"] = "no-store"
    $Response.ContentLength64 = $Bytes.Length
    $Response.OutputStream.Write($Bytes, 0, $Bytes.Length)
    $Response.OutputStream.Close()
}

function Send-Text($Response, [int]$Status, [string]$ContentType, [string]$Text) {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
    Send-Bytes $Response $Status $ContentType $bytes
}

function Send-Json($Response, [int]$Status, $Value) {
    Send-Text $Response $Status "application/json; charset=utf-8" (ConvertTo-JsonText $Value)
}

$envMap = Read-EnvFile (Join-Path $Root ".env")
$communityToken = [string]$envMap["COMMUNITY_TOKEN"]
$ownerId = [string]$envMap["OWNER_ID"]
if ([string]::IsNullOrWhiteSpace($communityToken) -or [string]::IsNullOrWhiteSpace($ownerId)) {
    throw "В .env нужны OWNER_ID и COMMUNITY_TOKEN."
}
$token = $communityToken

$rawData = [System.IO.File]::ReadAllText((Join-Path $Root "data.json"), [System.Text.UTF8Encoding]::new($false))
$data = (New-Object System.Web.Script.Serialization.JavaScriptSerializer).DeserializeObject($rawData)
$articles = New-Object "System.Collections.Generic.List[object]"
$allowedIds = @{}

foreach ($article in $data["response"]) {
    $id = [string]$article["id"]
    $allowedIds[$id] = $true
    $item = New-Dict
    $item["id"] = [int64]$article["id"]
    $item["group_id"] = [int64]$article["group_id"]
    $item["title"] = [string]$article["title"]
    $item["views"] = $(if ($null -eq $article["views"]) { 0 } else { [int64]$article["views"] })
    $item["creator_name"] = [string]$article["creator_name"]
    $item["editor_name"] = [string]$article["editor_name"]
    $item["edited"] = $(if ($null -eq $article["edited"]) { 0 } else { [int64]$article["edited"] })
    [void]$articles.Add($item)
}

$mime = @{
    ".html" = "text/html; charset=utf-8"
    ".css"  = "text/css; charset=utf-8"
    ".js"   = "application/javascript; charset=utf-8"
    ".svg"  = "image/svg+xml"
    ".json" = "application/json; charset=utf-8"
}

function Get-VkPage([string]$PageId) {
    $vkUrl = "https://api.vk.com/method/pages.get?owner_id=$([uri]::EscapeDataString($ownerId))&page_id=$PageId&need_html=1&access_token=$([uri]::EscapeDataString($token))&v=5.199"
    return Invoke-RestMethod -Uri $vkUrl -Method Get -Headers @{ "User-Agent" = "wiki-pages/1.0" }
}

$apiWarning = $null
if ($articles.Count -gt 0) {
    try {
        $probe = Get-VkPage ([string]$articles[0]["id"])
        if ($probe.error) {
            $apiWarning = [string]$probe.error.error_msg
            if ([string]::IsNullOrWhiteSpace($apiWarning)) { $apiWarning = "VK API вернул ошибку." }
        }
    } catch {
        $apiWarning = "Не удалось обратиться к VK API."
    }
}

$listener = New-Object System.Net.HttpListener
$prefix = "http://127.0.0.1:$Port/"
$listener.Prefixes.Add($prefix)
$listener.Start()
Write-Output "Wiki pages: $prefix ($($articles.Count) articles)"

$publicFull = [System.IO.Path]::GetFullPath($Public)
if (-not $publicFull.EndsWith([System.IO.Path]::DirectorySeparatorChar)) {
    $publicFull += [System.IO.Path]::DirectorySeparatorChar
}

try {
    while ($listener.IsListening) {
        $context = $listener.GetContext()
        try {
            $request = $context.Request
            $response = $context.Response
            $path = [System.Uri]::UnescapeDataString($request.Url.AbsolutePath)

            if ($path -eq "/api/articles") {
                $articlesJson = ConvertTo-JsonText $articles.ToArray()
                $warningJson = $(if ([string]::IsNullOrEmpty($apiWarning)) { "null" } else { ConvertTo-JsonText ([string]$apiWarning) })
                Send-Text $response 200 "application/json; charset=utf-8" "{`"articles`":$articlesJson,`"warning`":$warningJson}"
                continue
            }

            if ($path -eq "/api/page") {
                $pageId = [string]$request.QueryString["page_id"]
                if ($pageId -notmatch '^\d+$' -or -not $allowedIds.ContainsKey($pageId)) {
                    $err = New-Dict
                    $err["error"] = "Статья не найдена."
                    Send-Json $response 404 $err
                    continue
                }

                try {
                    $vkRaw = Get-VkPage $pageId
                } catch {
                    $err = New-Dict
                    $err["error"] = "Не удалось получить статью из VK API."
                    Send-Json $response 502 $err
                    continue
                }

                if ($vkRaw.error) {
                    $err = New-Dict
                    $message = [string]$vkRaw.error.error_msg
                    if ([string]::IsNullOrWhiteSpace($message)) { $message = "VK API вернул ошибку." }
                    $err["error"] = $message
                    Send-Json $response 502 $err
                    continue
                }

                $html = [string]$vkRaw.response.html
                if ($html) {
                    $html = [regex]::Replace($html, '(?is)<script\b[^>]*>.*?</script>', '')
                    $html = [regex]::Replace($html, '(?is)<style\b[^>]*>.*?</style>', '')
                }

                $payload = New-Dict
                $payload["id"] = $vkRaw.response.id
                $payload["title"] = [string]$vkRaw.response.title
                $payload["html"] = $html
                $payload["view_url"] = [string]$vkRaw.response.view_url
                Send-Json $response 200 $payload
                continue
            }

            if ($path -eq "/") { $path = "/index.html" }
            $relative = $path.TrimStart("/").Replace("/", [System.IO.Path]::DirectorySeparatorChar)
            $file = [System.IO.Path]::GetFullPath((Join-Path $Public $relative))
            if (-not $file.StartsWith($publicFull, [System.StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $file -PathType Leaf)) {
                Send-Text $response 404 "text/plain; charset=utf-8" "Not found"
                continue
            }

            $ext = [System.IO.Path]::GetExtension($file).ToLowerInvariant()
            $contentType = $mime[$ext]
            if (-not $contentType) { $contentType = "application/octet-stream" }
            Send-Bytes $response 200 $contentType ([System.IO.File]::ReadAllBytes($file))
        } catch {
            try {
                $err = New-Dict
                $err["error"] = "Внутренняя ошибка сервера."
                Send-Json $context.Response 500 $err
            } catch {}
        }
    }
} finally {
    if ($listener.IsListening) { $listener.Stop() }
    $listener.Close()
}
