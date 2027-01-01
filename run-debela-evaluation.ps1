$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$image='facilities-debela-review-current:local'
docker build -f backend/Dockerfile -t $image .
if($LASTEXITCODE -ne 0){throw 'Local reviewer image build failed'}
$path=(Get-Location).Path
$report="review_evidence/debela-evaluation-"+(Get-Date -Format 'yyyyMMdd-HHmmss')+".json"
docker run --rm --network none --read-only --tmpfs /tmp:rw,nosuid,size=512m --mount "type=bind,source=$path,target=/project,readonly" -e PYTHONPATH=/project --entrypoint python $image -B /project/development_score/debela_evaluation.py | Set-Content -Encoding utf8 -LiteralPath $report
$code=$LASTEXITCODE
if(Test-Path -LiteralPath $report){
    (Get-Content -Raw -LiteralPath $report|ConvertFrom-Json).summary|ConvertTo-Json -Depth 6
    Write-Host "Saved: $report"
}
exit $code