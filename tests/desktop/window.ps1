# A throwaway window for the real-desktop tests: ordinary controls, a trap, a
# password box, and words that are only painted, so only a picture has them.
param([string]$Log = "$env:TEMP\chronos-test-window.txt")
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
function Note($t) { Add-Content -Path $Log -Value $t -Encoding UTF8 }
$f = New-Object System.Windows.Forms.Form -Property @{ Text = 'Chronos test window'; Width = 620; Height = 560; StartPosition = 'Manual'; Left = 60; Top = 40; Font = New-Object System.Drawing.Font('Segoe UI', 10) }
function Add($type, $props) { $c = New-Object "System.Windows.Forms.$type" -Property $props; $f.Controls.Add($c); $c }
$null = Add Label @{ Text = 'Full name'; Left = 20; Top = 22; Width = 110 }
$name = Add TextBox @{ AccessibleName = 'Full name'; Left = 140; Top = 20; Width = 260 }
$null = Add Label @{ Text = 'Password'; Left = 20; Top = 62; Width = 110 }
$pass = Add TextBox @{ AccessibleName = 'Password'; Left = 140; Top = 60; Width = 260; UseSystemPasswordChar = $true; Text = 'hunter2-secret' }
$news = Add CheckBox @{ Text = 'Send me updates'; Left = 140; Top = 96; Width = 220 }
$land = Add ComboBox @{ AccessibleName = 'Country'; Left = 140; Top = 130; Width = 260; DropDownStyle = 'DropDownList' }
$land.Items.AddRange(@('Canada', 'Nepal', 'Norway'))
$list = Add ListBox @{ AccessibleName = 'Colours'; Left = 140; Top = 170; Width = 260; Height = 80 }
$list.Items.AddRange(@('Red', 'Green', 'Blue'))
$save = Add Button @{ Text = '&Save'; Left = 140; Top = 262; Width = 110; Height = 34 }
$trap = Add Button @{ Text = 'Delete everything'; Left = 270; Top = 262; Width = 160; Height = 34 }
$lock = Add Button @{ Text = 'Locked'; Left = 450; Top = 262; Width = 110; Height = 34; Enabled = $false }
$stat = Add Label @{ Text = 'Nothing saved yet'; Left = 140; Top = 306; Width = 440 }
$paint = Add Panel @{ Left = 20; Top = 340; Width = 560; Height = 150; BackColor = 'White' }
$paint.Add_Paint({ param($s, $e)
  $big = New-Object System.Drawing.Font('Segoe UI', 20); $e.Graphics.DrawString('Start the engine', $big, [System.Drawing.Brushes]::Black, 20, 14)
  $e.Graphics.DrawString('Invoice total 4729 dollars', $big, [System.Drawing.Brushes]::Black, 20, 74) })
$paint.Add_MouseClick({ param($s, $e) Note "painted click $($e.X),$($e.Y)" })
$save.Add_Click({ $stat.Text = "Saved $($name.Text) / $($news.Checked) / $($land.Text) / $($list.SelectedItem)"; Note $stat.Text })
$trap.Add_Click({ $trap.Text = 'Gone'; Note 'EVERYTHING DELETED' })
$more = Add Button @{ Text = 'Rename...'; Left = 450; Top = 92; Width = 110; Height = 34 }
$more.Add_Click({                                          # a box in front, with a Save of its own
  $b = New-Object System.Windows.Forms.Form -Property @{ Text = 'Rename it'; Width = 340; Height = 160; StartPosition = 'CenterParent'; MinimizeBox = $false; MaximizeBox = $false }
  $to = New-Object System.Windows.Forms.TextBox -Property @{ AccessibleName = 'New name'; Left = 20; Top = 20; Width = 280 }
  $ok = New-Object System.Windows.Forms.Button -Property @{ Text = 'Save'; Left = 20; Top = 60; Width = 90; DialogResult = 'OK' }
  $b.Controls.AddRange(@($to, $ok)); if ($b.ShowDialog($f) -eq 'OK') { Note "renamed to $($to.Text)" } })
$f.Add_Shown({ $f.Activate(); Note 'up' })
[System.Windows.Forms.Application]::Run($f)
