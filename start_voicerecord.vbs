' VoiceRecord fensterlos starten (kein PowerShell-Fenster).
' Doppelklick auf diese Datei -> Tool laeuft im Tray.
' Der Ordner wird NICHT fest verdrahtet, sondern aus dem Ort dieser
' Datei selbst bestimmt -> laeuft auf jedem Rechner, egal wo das Repo liegt.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh  = CreateObject("WScript.Shell")

base = fso.GetParentFolderName(WScript.ScriptFullName) & "\"
pyw  = base & ".venv\Scripts\pythonw.exe"
app  = base & "voicerecord.py"

If Not fso.FileExists(pyw) Then
    MsgBox "Python-Umgebung nicht gefunden:" & vbCrLf & pyw & vbCrLf & vbCrLf & _
           "Vermutlich fehlt der .venv-Ordner in diesem Verzeichnis.", _
           vbExclamation, "VoiceRecord"
    WScript.Quit 1
End If

If Not fso.FileExists(app) Then
    MsgBox "Hauptprogramm nicht gefunden:" & vbCrLf & app & vbCrLf & vbCrLf & _
           "Diese Datei muss im VoiceRecord-Ordner liegen.", _
           vbExclamation, "VoiceRecord"
    WScript.Quit 1
End If

' Arbeitsverzeichnis setzen, damit settings.json / vocab.txt gefunden werden
sh.CurrentDirectory = base
' 0 = unsichtbar, False = nicht warten
sh.Run """" & pyw & """ """ & app & """", 0, False
