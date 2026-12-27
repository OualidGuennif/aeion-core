<?php
// What aeion-core needs in BookStack: the account that writes the pages of Git, its token, and a first look.
// Repeating it is safe. What you change in the settings of BookStack stays as you left it.
require '/app/www/vendor/autoload.php';
$app = require '/app/www/bootstrap/app.php';
$app->make(Illuminate\Contracts\Console\Kernel::class)->bootstrap();

use BookStack\Activity\Models\Webhook;
use BookStack\Api\ApiToken;
use BookStack\Permissions\PermissionsRepo;
use BookStack\Users\Models\Role;
use BookStack\Users\Models\User;
use BookStack\Users\UserRepo;
use Illuminate\Support\Facades\Hash;

$given = [];
foreach (['ADMIN_PASSWORD', 'TOKEN_ID', 'TOKEN_SECRET'] as $name) {
    $given[$name] = getenv("AEION_$name") ?: '';
    if (strlen($given[$name]) < 32) {
        fwrite(STDERR, "aeion-core: BOOKSTACK_$name is missing from .env\n");
        exit(1);
    }
}

// The first start of BookStack makes an administrator with a known password.
$admin = User::query()->where('email', '=', 'admin@admin.com')->first();
if ($admin && Hash::check('password', $admin->password)) {
    $admin->password = Hash::make($given['ADMIN_PASSWORD']);
    $admin->save();
}

$role = Role::query()->where('display_name', '=', 'aeion-core')->first()
    ?? app(PermissionsRepo::class)->saveNewRole(['display_name' => 'aeion-core', 'description' => 'Writes the pages of Git. What it may see, the chat may find.', 'permissions' => [
        'access-api', 'bookshelf-view-all', 'book-view-all', 'chapter-view-all', 'page-view-all',
        'bookshelf-create-all', 'bookshelf-update-own', 'bookshelf-delete-own', 'book-create-all', 'book-update-own', 'book-delete-own',
        'chapter-create-own', 'chapter-update-own', 'chapter-delete-own', 'page-create-own', 'page-update-own', 'page-delete-own',
        'image-create-all', 'image-update-own', 'image-delete-own']]);
$writer = User::query()->where('email', '=', 'aeion-core@localhost')->first()
    ?? app(UserRepo::class)->createWithoutActivity(['name' => 'Git', 'email' => 'aeion-core@localhost', 'roles' => [$role->id]], true);

// The secret is random and long, so its hash can be a quick one: it is checked at each call.
$token = ApiToken::query()->where('token_id', '=', $given['TOKEN_ID'])->first()
    ?? ApiToken::query()->where('user_id', '=', $writer->id)->where('name', '=', 'aeion-core')->first() ?? new ApiToken();
$token->forceFill(['name' => 'aeion-core', 'token_id' => $given['TOKEN_ID'], 'secret' => password_hash($given['TOKEN_SECRET'], PASSWORD_BCRYPT, ['cost' => 4]),
    'user_id' => $writer->id, 'expires_at' => ApiToken::defaultExpiry()])->save();

// What the version before left: an account that only read, and a call at each change to a service that is gone.
Webhook::query()->where('name', '=', 'aeion-docs')->delete();
if ($reader = User::query()->where('email', '=', 'aeion-docs@localhost.test')->first()) {
    app(UserRepo::class)->destroy($reader);
}

$first = [
    'app-name' => 'Docs', 'app-logo' => 'none', 'app-homepage-type' => 'bookshelves',
    'registration-role' => Role::query()->where('display_name', '=', 'Viewer')->value('id'),
    'app-color' => '#f5f7f8', 'app-color-light' => 'rgba(67,95,69,0.12)', 'link-color' => '#1745ac',
    'app-color-dark' => '#111614', 'app-color-light-dark' => 'rgba(177,201,165,0.14)', 'link-color-dark' => '#94b8ff',
];
foreach (['bookshelf', 'book', 'chapter', 'page'] as $kind) {
    $first["$kind-color"] = '#435f45';
    $first["$kind-color-dark"] = '#b1c9a5';
}
foreach ($first as $name => $value) {
    if ($value && !BookStack\Settings\Setting::query()->where('setting_key', '=', $name)->exists()) {
        setting()->put($name, (string) $value);
    }
}
echo "BookStack is ready\n";
