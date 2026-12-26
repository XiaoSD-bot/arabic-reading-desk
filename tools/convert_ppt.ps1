param(
    [Parameter(Mandatory = $true)][string]$SourcePath,
    [Parameter(Mandatory = $true)][string]$OutputPath
)

$ErrorActionPreference = "Stop"
$powerPoint = $null
$presentation = $null

try {
    $powerPoint = New-Object -ComObject PowerPoint.Application
    # Open read-only, without an untitled copy, and without a visible window.
    $presentation = $powerPoint.Presentations.Open($SourcePath, -1, 0, 0)
    # 32 = ppSaveAsPDF. Export the rendered slides directly so legacy
    # organization charts, WordArt and compatibility graphics remain intact.
    $presentation.SaveAs($OutputPath, 32)
}
finally {
    if ($presentation) {
        try { $presentation.Close() } catch {}
    }
    if ($powerPoint) {
        try { $powerPoint.Quit() } catch {}
        try { [Runtime.InteropServices.Marshal]::ReleaseComObject($powerPoint) | Out-Null } catch {}
    }
}
