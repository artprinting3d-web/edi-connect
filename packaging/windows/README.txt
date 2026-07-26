EDi Connect - Windows
=====================

--- НА БЪЛГАРСКИ -----------------------------------------------------------

Какво ти трябва:
  Windows 10 или 11, 64-битов.

Обичайният начин - просто го пусни:
  1. Двоен клик върху printerp-bridge.exe. Това е всичко.
     Няма инсталиране. Отваря се прозорче, което оставяш да работи,
     докато печаташ. Затваряш го - спира.
  2. Windows ще каже, че издателят е непознат, защото файлът още не е
     подписан с търговски сертификат: "Повече информация" ->
     "Изпълни въпреки това".
  3. Отвори слайсъра и натисни "Свържи Bambu принтер". Той сам подава
     кода за сдвояване - не преписваш нищо.

По желание - като услуга (пуска се сама при стартиране на Windows):
  Десен клик върху install.bat -> "Изпълни като администратор".
  Регистрира услуга PrintERPBridge, която тръгва при всяко стартиране.
  Избери това само ако наистина го искаш.

Махане:
  Ако си го пускал само с двоен клик - изтрий файла. Толкова.
  Ако си пуснал install.bat - десен клик върху uninstall.bat ->
  "Изпълни като администратор".
  Настройките остават в %USERPROFILE%\.printerp-bridge\ - изтрий и тази
  папка, ако искаш да не остане нищо.

Ако нещо не тръгне:
  Пусни printerp-bridge.exe с двоен клик (не като услуга) и прочети какво
  пише в прозореца. Ако си инсталирал услугата, отвори services.msc и
  намери "PrintERP Bridge".

Връзка:
  https://edufacturing.com/edi-connect/  /  info@edufacturing.com


--- IN ENGLISH -------------------------------------------------------------

Requirements:
  Windows 10 or 11, 64-bit.

The usual way - just run it:
  1. Double-click printerp-bridge.exe. That is all.
     Nothing is installed. A window opens; leave it running while you
     print. Close it and it stops.
  2. Windows will say the publisher is unknown, because the file is not
     yet signed with a commercial certificate: "More info" ->
     "Run anyway".
  3. Open the slicer and click "Connect Bambu printer". It hands the
     pairing code over by itself - nothing to type.

Optional - as a service (starts automatically with Windows):
  Right-click install.bat -> "Run as administrator".
  Registers a PrintERPBridge service that starts on every boot.
  Choose this only if that is what you want.

Uninstall:
  If you only ever double-clicked it - delete the file. That is it.
  If you ran install.bat - right-click uninstall.bat -> "Run as
  administrator".
  Settings stay in %USERPROFILE%\.printerp-bridge\ - delete that folder
  too for a clean removal.

Troubleshooting:
  Double-click printerp-bridge.exe (not as a service) and read the
  console window. If you installed the service, open services.msc and
  find "PrintERP Bridge".

Contact:
  https://edufacturing.com/edi-connect/  /  info@edufacturing.com
