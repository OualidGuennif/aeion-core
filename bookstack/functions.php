<?php
// BookStack behind the gateway of aeion-core. The gateway says who is there; the pages of Git are read here, and edited in Git.
use BookStack\Entities\Models\Book;
use BookStack\Facades\Theme;
use BookStack\Theming\ThemeEvents;
use BookStack\Theming\ThemeViews;
use BookStack\Users\Models\Role;
use BookStack\Users\Models\User;
use BookStack\Users\UserRepo;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\RedirectResponse;

// Only the gateway reaches this container, and it lets nobody write these headers.
Theme::listen(ThemeEvents::WEB_MIDDLEWARE_BEFORE, function (Request $request) {
    if ($request->is('logout')) {
        auth()->logout();
        $request->session()->invalidate();
        return new RedirectResponse('/signout');
    }
    $email = (string) $request->headers->get('X-Aeion-Email');
    if ($email === '') {
        return null;
    }
    $user = auth()->user();
    if (!$user || $user->email !== $email) {
        $known = User::query()->where('email', '=', $email);
        if (!$known->exists()) {
            app(UserRepo::class)->createWithoutActivity([
                'name' => rawurldecode((string) $request->headers->get('X-Aeion-Name')) ?: $email, 'email' => $email, 'roles' => [(int) setting('registration-role')]], true);
        }
        $user = $known->first();  // Read again: the one just made does not know its role yet.
        auth()->login($user);
    }
    $admin = Role::getSystemRole('admin');
    $administers = $request->headers->get('X-Aeion-Role') === 'admin';
    if ($administers !== $user->hasSystemRole('admin')) {
        $administers ? $user->attachRole($admin) : $user->roles()->detach($admin->id);
        $user->unsetRelation('roles');
    }
    return $request->is('login') ? new RedirectResponse(url('/')) : null;
});

// A book of Git is for reading: whoever may write elsewhere does not write in it.
Theme::listen(ThemeEvents::APP_BOOT, function () {
    Book::created(function (Book $book) {
        if (user()->email === 'aeion-core@localhost') {
            foreach ([0 => false, user()->roles->first()->id => true] as $role => $writes) {
                $book->permissions()->create(['role_id' => $role, 'view' => true, 'create' => $writes, 'update' => $writes, 'delete' => $writes]);
            }
        }
    });
});

Theme::listen(ThemeEvents::THEME_REGISTER_VIEWS, function (ThemeViews $views) {
    $views->renderBefore('layouts.parts.custom-head', 'aeion.head');
});
